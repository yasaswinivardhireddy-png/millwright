"""Scheduled jobs in SQL Server, and alarms, baselines and partitions in PostgreSQL."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from psycopg.types.json import Jsonb

from millwright.__main__ import sensor_readings
from millwright.db import Postgres, Refused, SqlServer
from millwright.faults import FAULTS

from .conftest import TODAY
from .test_rules import open_order, set_status, stock


def changed(admin: SqlServer, job: str, **params: Any) -> int:
    count: int = admin.call(job, **params)[0]["changed"]
    return count


def test_preventive_orders_go_to_certified_technicians_once(admin: SqlServer) -> None:
    in_60_days = TODAY + dt.timedelta(days=60)
    assert changed(admin, "JobPreventiveOrders", Today=TODAY) == 0
    assert changed(admin, "JobPreventiveOrders", Today=in_60_days) == 4
    assert changed(admin, "JobPreventiveOrders", Today=in_60_days) == 0
    orders = admin.query("SELECT Asset, Technician, DueOn, Status, CreatedBy FROM maint.OrderView WHERE Fault = 'service' ORDER BY Asset")
    assert [o["Asset"] for o in orders] == ["CONV-01", "CONV-02", "PUMP-01", "PUMP-02"]
    assert all(o["DueOn"] >= in_60_days and o["Status"] == "proposed" and o["CreatedBy"] == "system" for o in orders)
    # George (pumps) and Ravi (conveyors) are out of date.
    assert {o["Technician"] for o in orders} <= {"Anil", "Fatima", "Divya"}


def test_undecided_proposals_release_their_parts(admin: SqlServer, agent: SqlServer) -> None:
    old, new = open_order(agent, "PUMP-01"), open_order(agent, "PUMP-02")
    admin.query("UPDATE maint.WorkOrder SET CreatedAt = DATEADD(hour, -49, SYSUTCDATETIME()) WHERE WorkOrderId = ?", old)
    assert stock(admin, "SEA-PU") == (6, 2)
    assert changed(admin, "JobCancelStaleProposals") == 1
    assert stock(admin, "SEA-PU") == (6, 1)
    status = {o["WorkOrderId"]: o["Status"] for o in admin.query("SELECT WorkOrderId, Status FROM maint.OrderView")}
    assert (status[old], status[new]) == ("cancelled", "proposed")


def test_overdue_orders_are_escalated_once(admin: SqlServer, agent: SqlServer) -> None:
    order = open_order(agent)
    later = TODAY + dt.timedelta(days=4)
    assert [changed(admin, "JobEscalateOverdue", Today=later) for _ in range(2)] == [1, 0]
    assert admin.query("SELECT Message FROM maint.Notification") == [{"Message": f"Order {order} (seal_leak on PUMP-02) is 4 days late."}]


def test_service_done_resets_the_interval(admin: SqlServer, app: SqlServer) -> None:
    changed(admin, "JobPreventiveOrders", Today=TODAY + dt.timedelta(days=60))
    order = admin.query("SELECT WorkOrderId FROM maint.OrderView WHERE Fault = 'service' AND Asset = 'CONV-01'")[0]["WorkOrderId"]
    with pytest.raises(Refused, match="has to stop"):
        set_status(app, order, "approved", "sam")
    set_status(app, order, "approved", "meera", ApprovedBy="meera")
    set_status(app, order, "started", "sam")
    set_status(app, order, "done", "sam")
    assert admin.query("SELECT DATEDIFF(day, LastServicedOn, SYSUTCDATETIME()) AS days FROM maint.Asset WHERE Tag = 'CONV-01'") == [{"days": 0}]


def send(telemetry: Postgres, asset: str, fault: str, **kwargs: Any) -> None:
    telemetry.query("CALL telemetry.ingest(%s)", [Jsonb(sensor_readings(asset, fault, dt.datetime.now(dt.UTC), **kwargs))])


def alarms(telemetry: Postgres) -> list[tuple[str, str]]:
    return [(a["asset"], a["metric"]) for a in telemetry.query("SELECT asset, metric FROM telemetry.alarm ORDER BY alarm_id")]


@pytest.mark.parametrize("fault", FAULTS)
def test_every_fault_raises_one_alarm_and_one_run(telemetry: Postgres, fault: str) -> None:
    send(telemetry, "PUMP-02", fault)
    send(telemetry, "PUMP-02", fault)  # sent twice, or still broken: no second alarm
    worst = max(FAULTS[fault].signs, key=lambda metric: abs(FAULTS[fault].signs[metric]))
    assert alarms(telemetry) == [("PUMP-02", worst)]
    assert telemetry.query("SELECT status FROM agent.run") == [{"status": "queued"}]


def test_two_bad_readings_are_not_an_alarm(telemetry: Postgres) -> None:
    send(telemetry, "PUMP-02", "seal_leak", count=2)
    assert alarms(telemetry) == []


def test_a_batch_can_hold_many_machines(telemetry: Postgres) -> None:
    now = dt.datetime.now(dt.UTC)
    batch = sensor_readings("PUMP-02", "seal_leak", now) + sensor_readings("MOTR-01", "coolant_loss", now)
    telemetry.query("CALL telemetry.ingest(%s)", [Jsonb(batch)])
    assert sorted(alarms(telemetry)) == [("MOTR-01", "temperature"), ("PUMP-02", "pressure")]


def test_baselines_learn_normal_and_ignore_the_hours_around_alarms(telemetry: Postgres) -> None:
    telemetry.query("UPDATE telemetry.baseline SET mean = 7 WHERE asset = 'PUMP-02' AND metric = 'pressure'")
    telemetry.query("INSERT INTO telemetry.reading SELECT 'PUMP-02', 'pressure', now() - n * interval '1 minute', "
                    "CASE WHEN n BETWEEN 200 AND 230 THEN 40 ELSE 6 + (n % 5) * 0.1 END FROM generate_series(1, 600) n")
    telemetry.query("TRUNCATE telemetry.alarm, agent.run, agent.step")
    telemetry.query("INSERT INTO telemetry.alarm (asset, metric, value, mean, sd, raised_at, closed_at) "
                    "VALUES ('PUMP-02', 'pressure', 40, 6, 1, now() - interval '225 minutes', now() - interval '195 minutes')")
    telemetry.query("CALL telemetry.refresh_baselines()")
    row = telemetry.query("SELECT round(mean::numeric, 1)::float AS mean, sd FROM telemetry.baseline "
                          "WHERE asset = 'PUMP-02' AND metric = 'pressure'")[0]
    assert row["mean"] == 6.2
    assert row["sd"] < 0.2


def test_partitions_are_made_ahead_and_old_ones_dropped(telemetry: Postgres) -> None:
    telemetry.query("CREATE TABLE IF NOT EXISTS telemetry.reading_20200101 PARTITION OF telemetry.reading "
                    "FOR VALUES FROM ('2020-01-01Z') TO ('2020-01-02Z')")
    telemetry.query("CALL telemetry.maintain_partitions(days_ahead => 3)")
    names = [r["relname"] for r in telemetry.query("SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                                                   "WHERE i.inhparent = 'telemetry.reading'::regclass ORDER BY 1")]
    today = dt.datetime.now(dt.UTC).date()
    assert "reading_20200101" not in names
    assert {f"reading_{today + dt.timedelta(days=n):%Y%m%d}" for n in range(-1, 4)} <= set(names)
