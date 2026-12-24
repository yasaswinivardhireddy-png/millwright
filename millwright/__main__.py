"""python -m millwright <command>"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import random
import signal
import threading

from psycopg.types.json import Jsonb

from .config import ModelSettings, Settings
from .db import Postgres
from .faults import BASELINES, FAULTS
from .llm import load_model


def sensor_readings(asset: str, fault: str, end: dt.datetime, count: int = 3) -> list[dict[str, object]]:
    """What the sensors of a machine with this fault would send, one round a minute. Same input, same values."""
    noise = random.Random(f"{asset} {fault}")
    return [
        {"asset": asset, "metric": metric, "at": (end - dt.timedelta(minutes=count - 1 - n)).isoformat(),
         "value": round(mean + sd * (FAULTS[fault].signs.get(metric, 0) + noise.gauss(0, 0.3)), 3)}
        for n in range(count) for metric, (mean, sd) in BASELINES.items()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(prog="millwright", description="An AI maintenance agent whose rules live in the database.")
    commands = parser.add_subparsers(dest="command", required=True)
    migrate = commands.add_parser("migrate", help="create or update both databases")
    migrate.add_argument("--agent-jobs", action="store_true", help="also schedule the jobs in SQL Server Agent")
    commands.add_parser("demo", help="empty the tables and fill in a small demo factory")
    commands.add_parser("worker", help="run the agent for every alarm")
    api = commands.add_parser("api", help="serve the API and the console")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    break_ = commands.add_parser("break", help="send the readings of a machine with a fault")
    break_.add_argument("asset", help="for example PUMP-02")
    break_.add_argument("fault", choices=FAULTS)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from . import migrate as setup

    if args.command == "migrate":
        settings = Settings()
        setup.migrate_sqlserver(settings)
        setup.migrate_postgres(settings.postgres)
        if args.agent_jobs:
            setup.install_agent_jobs(settings)
    elif args.command == "demo":
        setup.fill_demo(Settings())
    elif args.command == "break":
        telemetry = Postgres(Settings().postgres)
        telemetry.query("CALL telemetry.ingest(%s)", [Jsonb(sensor_readings(args.asset, args.fault, dt.datetime.now(dt.UTC)))])
        telemetry.close()
    elif args.command == "worker":
        from .worker import Worker

        stop = threading.Event()
        for name in (signal.SIGINT, signal.SIGTERM):
            signal.signal(name, lambda *_: stop.set())
        worker = Worker(Settings(), load_model(ModelSettings()))
        worker.run_forever(stop)
        worker.close()
    else:
        import uvicorn

        uvicorn.run("millwright.api:create_app", factory=True, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
