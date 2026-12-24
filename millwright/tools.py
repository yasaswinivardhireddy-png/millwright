"""What the agent can do. Every tool is a stored procedure call made with the agent's own login."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from .db import Postgres, Refused, SqlServer

FaultName = Literal["bearing_wear", "belt_slip", "winding_fault", "seal_leak", "clogged_filter", "coolant_loss"]


class Databases:
    def __init__(self, maintenance: SqlServer, telemetry: Postgres) -> None:
        self.maintenance = maintenance
        self.telemetry = telemetry


class LookAtMachine(BaseModel):
    """The machine, how far each sensor is from normal, and its last orders with the technicians' notes."""

    asset: str

    def run(self, db: Databases) -> Any:
        machine = db.maintenance.call("AssetInfo", Asset=self.asset)[0]
        sensors = db.telemetry.query("SELECT * FROM telemetry.sensor_summary(%s)", [self.asset])
        return {"machine": machine, "sensors": sensors, "orders": db.maintenance.call("AssetHistory", Asset=self.asset)}


class FindParts(BaseModel):
    """Parts that fit the machine: what they fix, their cost and how many are available."""

    asset: str

    def run(self, db: Databases) -> Any:
        return db.maintenance.call("FindParts", Asset=self.asset)


class FindTechnicians(BaseModel):
    """All technicians, until when each is certified for this kind of machine, and their open orders."""

    asset: str

    def run(self, db: Databases) -> Any:
        return db.maintenance.call("FindTechnicians", Asset=self.asset)


class PartLine(BaseModel):
    sku: str
    quantity: int


class OpenWorkOrder(BaseModel):
    """Open a work order and reserve its parts. It starts as proposed."""

    asset: str
    fault: FaultName
    stops_machine: bool = Field(description="Whether the machine has to stop for this repair.")
    technician_id: int
    parts: list[PartLine]
    due_on: dt.date
    notes: str = Field(max_length=1000, description="One or two sentences for the technician: what is wrong and how you know.")

    def run(self, db: Databases, request_id: str | None = None) -> Any:
        return db.maintenance.call(
            "OpenWorkOrder", Asset=self.asset, Fault=self.fault, StopsMachine=self.stops_machine, TechnicianId=self.technician_id,
            Parts=json.dumps([p.model_dump() for p in self.parts]), DueOn=self.due_on, Notes=self.notes, RequestId=request_id)[0]


class SetStatus(BaseModel):
    """Change the status of a work order."""

    work_order_id: int
    status: Literal["approved", "started", "done", "cancelled"]
    approved_by: str | None = Field(default=None, description="Login of the person who approved it.")

    def run(self, db: Databases) -> Any:
        return db.maintenance.call("SetStatus", WorkOrderId=self.work_order_id, Status=self.status, ApprovedBy=self.approved_by)[0]


class Finish(BaseModel):
    """End the run with a short summary for the planner."""

    summary: str = Field(max_length=600)

    def run(self, db: Databases) -> Any:
        return {"ok": True}


TOOLS: dict[str, type[BaseModel]] = {
    "look_at_machine": LookAtMachine, "find_parts": FindParts, "find_technicians": FindTechnicians,
    "open_work_order": OpenWorkOrder, "set_status": SetStatus, "finish": Finish,
}

SCHEMAS: list[dict[str, Any]] = [
    {"type": "function", "function": {"name": name, "description": tool.__doc__, "parameters": tool.model_json_schema()}}
    for name, tool in TOOLS.items()
]


def use(db: Databases, name: str, arguments: str, request_id: str | None = None) -> tuple[Any, bool]:
    """Runs a tool the model asked for. Returns its result, and whether a rule refused it.

    A refusal is an answer, not a crash: the agent reads why and can do something else.
    """
    if name not in TOOLS:
        return {"error": f"There is no tool {name}."}, False
    try:
        tool = TOOLS[name].model_validate_json(arguments or "{}")
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors())
        return {"error": f"Wrong arguments: {problems}"}, False
    try:
        return tool.run(db, request_id) if isinstance(tool, OpenWorkOrder) else tool.run(db), False  # type: ignore[attr-defined]
    except Refused as e:
        return {"error": str(e)}, True
