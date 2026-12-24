"""The agent, the worker and the API together, with the scripted stand-in for the model."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from millwright.__main__ import sensor_readings
from millwright.api import create_app
from millwright.config import ApiSettings, Settings
from millwright.db import Postgres, SqlServer
from millwright.faults import FAULTS
from millwright.llm import Message, Model, Scripted
from millwright.tools import Databases, use
from millwright.worker import Worker

from .conftest import TODAY
from .test_jobs_and_telemetry import send

KEYS = ApiSettings(jwt_secret="s" * 32, device_key="d" * 16)


class Script:
    """A model that says exactly what a test tells it to."""

    def __init__(self, *turns: dict[str, Any] | Exception) -> None:
        self.turns, self.heard = list(turns), list[Message]()

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        self.heard = messages
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return Scripted._call(len(messages), **turn)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings, KEYS)) as c:
        yield c


def sign_in(client: TestClient, login: str = "meera") -> dict[str, str]:
    answer = client.post("/api/login", json={"login": login, "password": "millwright-demo"})
    assert answer.status_code == 200
    return {"Authorization": f"Bearer {answer.json()['token']}"}


def work(settings: Settings, model: Model) -> None:
    worker = Worker(settings, model, TODAY)
    worker.collect_decisions()
    while worker.run_one():
        pass
    worker.close()


def run_of(telemetry: Postgres) -> dict[str, Any]:
    return telemetry.query("SELECT * FROM agent.run")[0]


ORDER = {"asset": "PUMP-02", "fault": "seal_leak", "stops_machine": False, "technician_id": 1, "parts": [{"sku": "SEA-PU", "quantity": 1}],
         "due_on": "2026-12-02", "notes": "Pressure low."}


@pytest.mark.parametrize("fault", FAULTS)
def test_every_fault_is_booked_correctly(settings: Settings, telemetry: Postgres, app: SqlServer, fault: str) -> None:
    asset = {"pump": "PUMP-02", "conveyor": "CONV-01", "compressor": "COMP-02"}[FAULTS[fault].kinds[0]]
    send(telemetry, asset, fault)
    work(settings, Scripted())
    order = app.query("SELECT * FROM maint.OrderView WHERE Status IN ('proposed', 'approved')")[0]
    assert (order["Asset"], order["Fault"], order["StopsMachine"]) == (asset, fault, FAULTS[fault].stops_machine)
    assert order["Status"] == ("proposed" if order["NeedsPersonBecause"] else "approved")
    assert run_of(telemetry)["status"] == ("waiting" if order["NeedsPersonBecause"] else "done")


def test_from_sensor_to_finished_repair(client: TestClient, settings: Settings, telemetry: Postgres, app: SqlServer) -> None:
    me = sign_in(client)
    readings = sensor_readings("PUMP-01", "seal_leak", dt.datetime.now(dt.UTC))
    assert client.post("/api/readings", json=readings, headers={"X-Device-Key": KEYS.device_key}).json() == {"accepted": 12}
    work(settings, Scripted())
    run = client.get("/api/runs", headers=me).json()[0]
    assert (run["asset"], run["status"]) == ("PUMP-01", "waiting")
    steps = client.get(f"/api/runs/{run['run_id']}/steps", headers=me).json()
    assert [s["tool"] for s in steps if s["refused"]] == ["set_status"]

    order = run["work_order_id"]
    assert client.post(f"/api/orders/{order}/decision", json={"approve": True, "comment": "After lunch"}, headers=me).json()["status"] == "approved"

    work(settings, Scripted())
    run = client.get("/api/runs", headers=me).json()[0]
    assert run["status"] == "done"
    assert run["summary"].endswith("Approved by Meera (planner). They said: After lunch")

    for status in ("started", "done"):
        assert client.post(f"/api/orders/{order}/status", json={"status": status}, headers=me).json()["status"] == status
    assert telemetry.query("SELECT count(*) AS n FROM telemetry.alarm WHERE closed_at IS NULL") == [{"n": 0}]


def test_rejected_order_is_replanned(client: TestClient, settings: Settings, telemetry: Postgres, app: SqlServer) -> None:
    send(telemetry, "PUMP-01", "seal_leak")
    first, second = ORDER | {"asset": "PUMP-01"}, ORDER | {"asset": "PUMP-01", "technician_id": 5}
    work(settings, Script({"open_work_order": first}, {"finish": {"summary": "Seal"}}))
    order = run_of(telemetry)["work_order_id"]
    answer = client.post(f"/api/orders/{order}/decision", json={"approve": False, "comment": "Divya should do it"}, headers=sign_in(client))
    assert answer.json()["status"] == "cancelled"
    model = Script({"open_work_order": second}, {"finish": {"summary": "Seal, by Divya"}})
    work(settings, model)
    assert "Meera (planner) rejected order" in str(model.heard)
    assert "They said: Divya should do it" in str(model.heard)
    run = run_of(telemetry)
    assert run["status"] == "waiting"
    assert run["work_order_id"] != order
    assert app.query("SELECT Technician FROM maint.OrderView WHERE WorkOrderId = ?", run["work_order_id"]) == [{"Technician": "Divya"}]


def test_crash_after_booking_does_not_book_twice(settings: Settings, telemetry: Postgres, app: SqlServer) -> None:
    send(telemetry, "PUMP-02", "seal_leak")
    worker = Worker(settings, Script({"open_work_order": ORDER}, {"finish": {"summary": "Booked"}}), TODAY)
    record_step = worker._telemetry.query

    def die_after_booking(sql: str, params: Any = None) -> Any:
        if "INSERT INTO agent.step" in sql:
            raise ConnectionError("the process died here")
        return record_step(sql, params)

    worker._telemetry.query = die_after_booking  # type: ignore[method-assign]
    worker.run_one()
    worker.close()
    open_orders = "SELECT WorkOrderId FROM maint.OrderView WHERE Status IN ('proposed', 'approved')"
    assert len(app.query(open_orders)) == 1
    assert run_of(telemetry)["status"] == "running"

    telemetry.query("UPDATE agent.run SET leased_until = now() - interval '1 second'")
    work(settings, Script({"finish": {"summary": "Booked"}}))
    order = app.query(open_orders)
    assert len(order) == 1
    assert run_of(telemetry)["work_order_id"] == order[0]["WorkOrderId"]


def test_a_broken_model_ends_in_a_run_for_a_person(settings: Settings, telemetry: Postgres) -> None:
    send(telemetry, "PUMP-02", "seal_leak")
    worker = Worker(settings, Script(*[ConnectionError("model is down")] * 3), TODAY)
    for _ in range(3):
        assert worker.run_one()
        telemetry.query("UPDATE agent.run SET leased_until = now() - interval '1 second'")
    assert not worker.run_one()
    worker.close()
    run = run_of(telemetry)
    assert run["status"] == "failed"
    assert "A planner has to look at this alarm" in run["summary"]


def test_an_agent_that_never_finishes_is_stopped(settings: Settings, telemetry: Postgres) -> None:
    send(telemetry, "PUMP-02", "seal_leak")
    work(settings, Script(*[{"find_parts": {"asset": "PUMP-02"}}] * 10))
    assert run_of(telemetry)["status"] == "failed"
    assert telemetry.query("SELECT count(*) AS n FROM agent.step") == [{"n": 10}]


@pytest.mark.parametrize(("tool", "arguments", "says"), [
    ("drop_tables", "{}", "There is no tool drop_tables"),
    ("open_work_order", '{"asset": "PUMP-02"}', "Wrong arguments"),
    ("open_work_order", "not json", "Wrong arguments"),
    ("open_work_order", json.dumps(ORDER | {"fault": "ghosts"}), "Wrong arguments: fault"),
    ("find_parts", '{"asset": "PUMP-02\'; DROP TABLE maint.Part; --"}', None),
])
def test_nonsense_from_the_model_is_an_answer_not_a_crash(dbs: Databases, tool: str, arguments: str, says: str | None) -> None:
    result, refused = use(dbs, tool, arguments)
    assert not refused
    assert (says in result["error"]) if says else result == []


def test_api_keeps_strangers_out(client: TestClient) -> None:
    assert client.get("/api/orders").status_code in (401, 403)
    assert client.get("/api/orders", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert client.post("/api/login", json={"login": "meera", "password": "wrong"}).status_code == 401
    assert client.post("/api/login", json={"login": "nobody", "password": "wrong"}).status_code == 401
    assert client.post("/api/readings", json=[], headers={"X-Device-Key": "wrong"}).status_code == 401


def test_rules_hold_for_people_too(client: TestClient, agent: SqlServer) -> None:
    from .test_rules import open_order

    order = open_order(agent, "PUMP-01")
    refused = client.post(f"/api/orders/{order}/decision", json={"approve": True}, headers=sign_in(client, "sam"))
    assert (refused.status_code, "higher limit" in refused.json()["detail"]) == (409, True)
    assert client.post("/api/orders/99999/decision", json={"approve": True}, headers=sign_in(client)).status_code == 404
