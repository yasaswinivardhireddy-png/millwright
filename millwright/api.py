"""The web API. People sign in; every change they make is a stored procedure call in their name."""

import datetime as dt
import hmac
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, Field

from .config import ApiSettings, Settings
from .db import NotFound, Postgres, Refused, SqlServer
from .migrate import hash_password

WEB = Path(__file__).resolve().parent.parent / "web" / "dist"


class Login(BaseModel):
    login: str = Field(max_length=60)
    password: str = Field(max_length=200)


class Reading(BaseModel):
    asset: str = Field(max_length=20)
    metric: str = Field(max_length=20)
    at: AwareDatetime
    value: float = Field(allow_inf_nan=False)


class Decision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=400)


class Progress(BaseModel):
    status: Literal["started", "done", "cancelled"]


def create_app(settings: Settings | None = None, api: ApiSettings | None = None) -> FastAPI:
    settings, api = settings or Settings(), api or ApiSettings()
    maintenance, telemetry = SqlServer(settings.app), Postgres(settings.postgres)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Any:
        yield
        telemetry.close()

    app = FastAPI(title="Millwright", lifespan=lifespan)

    @app.exception_handler(Refused)
    def refused(_: Request, e: Refused) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, status_code=404 if isinstance(e, NotFound) else 409)

    def signed_in(token: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]) -> str:
        try:
            return str(jwt.decode(token.credentials, api.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})["sub"])
        except jwt.InvalidTokenError as e:
            raise HTTPException(401, "Sign in again.") from e

    Person = Annotated[str, Depends(signed_in)]

    @app.get("/healthz")
    def health() -> dict[str, str]:
        maintenance.query("SELECT 1 AS ok")
        telemetry.query("SELECT 1")
        return {"status": "ok"}

    @app.post("/api/login")
    def login(body: Login) -> dict[str, Any]:
        found = maintenance.query("SELECT Login, Name, PasswordHash, ApprovalLimit FROM maint.Person WHERE Login = ?", body.login)
        # Hash even for unknown names, so that the time taken does not reveal who exists.
        stored = found[0]["PasswordHash"] if found else hash_password("nobody", b"0" * 16)
        given = hash_password(body.password, bytes.fromhex(stored.split("$")[0]))
        if not hmac.compare_digest(given, stored) or not found:
            raise HTTPException(401, "Wrong name or password.")
        expires = dt.datetime.now(dt.UTC) + dt.timedelta(hours=8)
        token = jwt.encode({"sub": found[0]["Login"], "exp": expires}, api.jwt_secret, algorithm="HS256")
        return {"token": token, "name": found[0]["Name"], "approval_limit": found[0]["ApprovalLimit"]}

    @app.post("/api/readings", status_code=202)
    def readings(body: Annotated[list[Reading], Field(max_length=5000)], x_device_key: Annotated[str, Header()]) -> dict[str, int]:
        if not hmac.compare_digest(x_device_key, api.device_key):
            raise HTTPException(401, "Unknown device.")
        telemetry.query("CALL telemetry.ingest(%s)", [Jsonb([r.model_dump(mode="json") for r in body])])
        return {"accepted": len(body)}

    @app.get("/api/runs")
    def runs(_: Person) -> list[dict[str, Any]]:
        return telemetry.query(
            "SELECT r.run_id, r.status, r.work_order_id, r.summary, r.created_at, a.asset, a.metric, "
            "round(a.value::numeric, 1)::float AS value, round(a.mean::numeric, 1)::float AS normal "
            "FROM agent.run r JOIN telemetry.alarm a USING (alarm_id) ORDER BY r.created_at DESC LIMIT 50")

    @app.get("/api/runs/{run_id}/steps")
    def steps(run_id: UUID, _: Person) -> list[dict[str, Any]]:
        return telemetry.query("SELECT n, tool, input, output, refused, at FROM agent.step WHERE run_id = %s ORDER BY n", [run_id])

    @app.get("/api/orders")
    def orders(_: Person, open_only: bool = True) -> list[dict[str, Any]]:
        where = "WHERE Status IN ('proposed', 'approved', 'started')" if open_only else ""
        return maintenance.query(f"SELECT TOP (100) * FROM maint.OrderView {where} ORDER BY WorkOrderId DESC")

    @app.post("/api/orders/{order_id}/decision")
    def decide(order_id: int, body: Decision, person: Person) -> dict[str, Any]:
        order = maintenance.call("SetStatus", person=person, WorkOrderId=order_id, Status="approved" if body.approve else "cancelled",
                                 ApprovedBy=person if body.approve else None, Comment=body.comment)[0]
        telemetry.query("SELECT pg_notify('agent_run', '')")  # the worker looks up the decision
        return order

    @app.post("/api/orders/{order_id}/status")
    def progress(order_id: int, body: Progress, person: Person) -> dict[str, Any]:
        order = maintenance.call("SetStatus", person=person, WorkOrderId=order_id, Status=body.status)[0]
        if body.status in ("done", "cancelled"):
            telemetry.query("UPDATE telemetry.alarm SET closed_at = now() WHERE closed_at IS NULL AND alarm_id IN "
                            "(SELECT alarm_id FROM agent.run WHERE work_order_id = %s)", [order_id])
        return order

    @app.get("/api/parts")
    def parts(_: Person) -> list[dict[str, Any]]:
        return maintenance.query(
            "SELECT p.Sku, p.Name, p.UnitCost, p.OnHand, p.Reserved, r.Quantity AS OnOrder FROM maint.Part p "
            "LEFT JOIN maint.PurchaseRequest r ON r.PartId = p.PartId AND r.ReceivedAt IS NULL ORDER BY p.Sku")

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True))
    return app
