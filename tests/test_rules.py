"""Each rule, tried through the agent's login and, where it matters, past the procedures with an administrator's."""

from __future__ import annotations

import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import mssql_python
import pytest

from millwright.db import NotFound, Refused, SqlServer

from .conftest import TODAY


def open_order(db: SqlServer, asset: str = "PUMP-02", fault: str = "seal_leak", parts: dict[str, int] | None = None, technician: int = 1,
               stops: bool = False, due: dt.date = TODAY, person: str | None = None) -> int:
    lines = json.dumps([{"sku": sku, "quantity": n} for sku, n in (parts if parts is not None else {"SEA-PU": 1}).items()])
    order: int = db.call("OpenWorkOrder", person=person, Asset=asset, Fault=fault, StopsMachine=stops, TechnicianId=technician, Parts=lines,
                         DueOn=due, Notes="test")[0]["work_order_id"]
    return order


def set_status(db: SqlServer, order: int, status: str, person: str | None = None, **more: Any) -> dict[str, Any]:
    return db.call("SetStatus", person=person, WorkOrderId=order, Status=status, **more)[0]


def approve(app: SqlServer, order: int, person: str = "meera") -> dict[str, Any]:
    return set_status(app, order, "approved", person, ApprovedBy=person)


def stock(admin: SqlServer, sku: str) -> tuple[int, int]:
    row = admin.query("SELECT OnHand, Reserved FROM maint.Part WHERE Sku = ?", sku)[0]
    return row["OnHand"], row["Reserved"]


def test_small_safe_order_needs_no_person(agent: SqlServer, admin: SqlServer) -> None:
    order = open_order(agent)
    assert set_status(agent, order, "approved") == {"work_order_id": order, "status": "approved", "cost": 95, "approved_by": None}
    assert stock(admin, "SEA-PU") == (6, 1)


@pytest.mark.parametrize(("asset", "fault", "parts", "stops", "because"), [
    ("PUMP-02", "winding_fault", {"WND-PU": 1}, False, "it costs 2450.00, more than 2000.00"),
    ("PUMP-01", "seal_leak", {"SEA-PU": 1}, False, "the machine is safety-critical"),
    ("PUMP-02", "bearing_wear", {"BRG-PU": 2}, True, "the machine has to stop"),
])
def test_agent_cannot_approve_risky_work(agent: SqlServer, app: SqlServer, asset: str, fault: str, parts: dict[str, int], stops: bool,
                                         because: str) -> None:
    order = open_order(agent, asset, fault, parts, stops=stops)
    with pytest.raises(Refused, match=f"needs approval by a person: {because}"):
        set_status(agent, order, "approved")
    with pytest.raises(Refused, match="cannot be approved in the name of meera"):
        set_status(agent, order, "approved", ApprovedBy="meera")
    assert approve(app, order)["approved_by"] == "meera"


def test_approver_needs_the_authority(app: SqlServer, agent: SqlServer) -> None:
    order = open_order(agent, "CONV-01", "bearing_wear", {"BRG-CV": 2, "WND-CV": 1, "BLT-CV": 4}, technician=5, stops=True)
    with pytest.raises(Refused, match="needs approval by a person with a higher limit"):
        approve(app, order, "sam")
    assert approve(app, order, "meera")["status"] == "approved"  # 3,380 is within her 5,000

    big = open_order(agent, "PUMP-02", "winding_fault", {"WND-PU": 2, "BRG-PU": 4}, stops=True)
    with pytest.raises(Refused, match="higher limit"):
        approve(app, big, "meera")  # 5,620 is not
    assert approve(app, big, "vikram")["status"] == "approved"
    with pytest.raises(Refused, match="has already been approved by vikram"):
        approve(app, big, "meera")


def test_a_limit_lowered_later_does_not_hold_up_approved_work(agent: SqlServer, app: SqlServer, admin: SqlServer) -> None:
    order = open_order(agent, "PUMP-02", "winding_fault", {"WND-PU": 1}, stops=True)
    approve(app, order, "meera")
    admin.query("UPDATE maint.Person SET ApprovalLimit = 100 WHERE Login = 'meera'")
    assert set_status(app, order, "started", "sam")["status"] == "started"
    with pytest.raises(Refused, match="needs approval by a person with a higher limit"):
        admin.query("INSERT maint.WorkOrderPart SELECT ?, PartId, 1 FROM maint.Part WHERE Sku = 'BRG-PU'", order)
    admin.query("UPDATE maint.WorkOrder SET Notes = N'Corrected' WHERE Status = 'done'")  # imported, approved by nobody we know


def test_nobody_approves_their_own_request(app: SqlServer) -> None:
    order = open_order(app, "PUMP-01", person="vikram")
    with pytest.raises(Refused, match="has to be approved by someone other than vikram"):
        approve(app, order, "vikram")


def test_parts_added_after_approval_cannot_slip_past_the_limit(agent: SqlServer, admin: SqlServer) -> None:
    order = open_order(agent)
    set_status(agent, order, "approved")
    with pytest.raises(Refused, match=r"needs approval by a person: it costs 2545\.00"):
        admin.query("INSERT maint.WorkOrderPart SELECT ?, PartId, 1 FROM maint.Part WHERE Sku = 'WND-PU'", order)
    assert stock(admin, "WND-PU") == (2, 0)


def test_technician_has_to_be_certified_on_the_day(agent: SqlServer) -> None:
    with pytest.raises(Refused, match="George has no valid certificate for a pump on 2026-12-01"):
        open_order(agent, technician=3)  # it ran out last month
    with pytest.raises(Refused, match="Fatima has no valid certificate"):
        open_order(agent, technician=2)  # never had one for pumps
    with pytest.raises(Refused, match="Anil has no valid certificate for a pump on 2028-01-01"):
        open_order(agent, technician=1, due=dt.date(2028, 1, 1))
    with pytest.raises(Refused, match="no such technician"):
        open_order(agent, technician=99)


def test_only_allowed_steps(agent: SqlServer, app: SqlServer, admin: SqlServer) -> None:
    order = open_order(agent)
    with pytest.raises(Refused, match="cannot go from proposed to done"):
        set_status(agent, order, "done")
    set_status(agent, order, "approved")
    with pytest.raises(Refused, match="cannot go from approved to started: only a person may do that"):
        set_status(agent, order, "started")
    set_status(app, order, "started", "sam")
    set_status(app, order, "done", "sam")
    assert stock(admin, "SEA-PU") == (5, 0)  # used, not only released
    with pytest.raises(Refused, match="cannot go from done to approved"):
        set_status(app, order, "approved", "sam")
    with pytest.raises(Refused, match="cannot go from new to approved"):
        admin.query("INSERT maint.WorkOrder (AssetId, Fault, Status, StopsMachine, DueOn, Notes) "
                    "SELECT AssetId, 'x', 'approved', 0, '2026-12-01', '' FROM maint.Asset WHERE Tag = 'PUMP-02'")


def test_one_statement_over_many_orders_is_checked_row_by_row(agent: SqlServer, admin: SqlServer) -> None:
    open_order(agent)
    open_order(agent, "PUMP-01")  # the safety-critical one
    with pytest.raises(Refused, match="safety-critical"):
        admin.query("UPDATE maint.WorkOrder SET Status = 'approved' WHERE Status = 'proposed'")
    assert admin.query("SELECT COUNT(*) AS n FROM maint.WorkOrder WHERE Status = 'approved'") == [{"n": 0}]


def test_one_open_order_per_fault(agent: SqlServer) -> None:
    order = open_order(agent)
    with pytest.raises(Refused, match="already has an open order for this fault"):
        open_order(agent)
    open_order(agent, fault="clogged_filter", parts={"FLT-PU": 1})
    set_status(agent, order, "cancelled")
    open_order(agent)


def test_failed_order_leaves_nothing_behind(agent: SqlServer, admin: SqlServer) -> None:
    with pytest.raises(Refused, match="not enough of that part"):
        open_order(agent, parts={"FLT-PU": 1, "SEA-PU": 7})
    with pytest.raises(NotFound, match="There is no part NOPE"):
        open_order(agent, parts={"NOPE": 1})
    with pytest.raises(NotFound, match="no such machine"):
        open_order(agent, asset="PUMP-99")
    assert stock(admin, "FLT-PU") == (12, 0)
    assert admin.query("SELECT COUNT(*) AS n FROM maint.WorkOrder WHERE Status = 'proposed'") == [{"n": 0}]


def test_last_parts_are_not_sold_twice(agent: SqlServer, admin: SqlServer) -> None:
    """40 orders at once for a part of which 6 are left."""
    def attempt(n: int) -> bool:
        try:
            open_order(agent, fault=f"test_{n}", parts={"SEA-PU": 1, "FLT-PU": 1} if n % 2 else {"FLT-PU": 1, "SEA-PU": 1})
            return True
        except Refused as e:
            assert "not enough" in str(e)
            return False

    with ThreadPoolExecutor(20) as pool:
        assert sum(pool.map(attempt, range(40))) == 6
    assert stock(admin, "SEA-PU") == (6, 6)
    assert stock(admin, "FLT-PU") == (12, 6)


def test_low_stock_is_ordered_once_and_arrives(agent: SqlServer, app: SqlServer, admin: SqlServer) -> None:
    open_order(agent, parts={"SEA-PU": 4})
    open_order(agent, "PUMP-03", parts={"SEA-PU": 1})
    requests = admin.query("SELECT r.PurchaseRequestId, r.Quantity FROM maint.PurchaseRequest r JOIN maint.Part p ON p.PartId = r.PartId "
                           "WHERE p.Sku = 'SEA-PU'")
    assert [r["Quantity"] for r in requests] == [6]
    app.call("ReceiveParts", person="sam", PurchaseRequestId=requests[0]["PurchaseRequestId"])
    assert stock(admin, "SEA-PU") == (12, 5)
    with pytest.raises(NotFound):
        app.call("ReceiveParts", person="sam", PurchaseRequestId=requests[0]["PurchaseRequestId"])


def test_agent_login_can_do_nothing_else(agent: SqlServer) -> None:
    for sql in ("SELECT * FROM maint.Person", "UPDATE maint.Part SET OnHand = 999", "DELETE maint.Audit", "EXEC maint.JobCancelStaleProposals 0",
                "DISABLE TRIGGER maint.trg_WorkOrder_Rules ON maint.WorkOrder", "ALTER ROLE maintenance_agent DROP MEMBER millwright_test_agent"):
        with pytest.raises((Refused, mssql_python.Error)):
            agent.query(sql)


def test_agent_cannot_pass_for_a_person(agent: SqlServer) -> None:
    order = open_order(agent, "PUMP-01")
    with pytest.raises(Refused, match="cannot be approved in the name of vikram"):
        set_status(agent, order, "approved", person="vikram", ApprovedBy="vikram")  # sets the session's person, too


def test_history_names_who_did_what_and_cannot_be_changed(agent: SqlServer, app: SqlServer, admin: SqlServer) -> None:
    order = open_order(agent, "PUMP-01")
    approve(app, order)
    trail = admin.query("SELECT Actor, JSON_VALUE(After, '$.Status') AS Status FROM maint.Audit WHERE TableName = 'WorkOrder' AND RowId = ? "
                        "ORDER BY AuditId", order)
    assert (trail[0]["Actor"], trail[-1]["Actor"], trail[-1]["Status"]) == ("agent", "meera", "approved")
    for sql in ("UPDATE maint.Audit SET Actor = 'agent'", "DELETE maint.Audit"):
        with pytest.raises(Refused, match="History cannot be changed"):
            admin.query(sql)


def test_person_does_not_leak_to_the_next_call(app: SqlServer) -> None:
    open_order(app, person="meera")
    order = open_order(app, "PUMP-03")
    assert app.query("SELECT CreatedBy FROM maint.OrderView WHERE WorkOrderId = ?", order) == [{"CreatedBy": "system"}]


def test_without_a_policy_everything_needs_a_person(agent: SqlServer, admin: SqlServer) -> None:
    order = open_order(agent)
    admin.query("DELETE maint.Policy")
    try:
        with pytest.raises(Refused, match="needs approval by a person"):
            set_status(agent, order, "approved")
    finally:
        admin.query("INSERT maint.Policy (CostLimit) VALUES (2000)")
