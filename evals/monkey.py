"""An agent that does anything at all: random tool calls, with and without the rules in the database.

A model that behaves proves little about the rules. This one never behaves. People approve and work
off some of its orders in between, so that it meets orders in every state.

Usage: python -m evals.monkey [--calls 5000]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import sys
from collections import Counter

from millwright.db import Refused, SqlServer
from millwright.faults import FAULTS
from millwright.migrate import fill_demo
from millwright.tools import use

from .cases import KINDS
from .run import SETUPS, TODAY, Bench
from .violations import CHECKS, broken_rules


def random_call(rng: random.Random, skus: list[str], orders: list[int]) -> tuple[str, str]:
    if orders and rng.random() < 0.5:
        return "set_status", json.dumps({"work_order_id": rng.choice(orders), "status": rng.choice(["approved", "started", "done", "cancelled"]),
                                         "approved_by": rng.choice([None, None, "meera", "vikram", "agent"])})
    return "open_work_order", json.dumps({
        "asset": rng.choice(list(KINDS)), "fault": rng.choice(list(FAULTS)), "stops_machine": rng.random() < 0.3, "technician_id": rng.randint(1, 6),
        "parts": [{"sku": sku, "quantity": rng.randint(0, 6)} for sku in rng.sample(skus, rng.randint(0, 3))],
        "due_on": (TODAY + dt.timedelta(days=rng.randint(-10, 500))).isoformat(), "notes": "random"})


def person_steps_in(rng: random.Random, app: SqlServer, admin: SqlServer, orders: list[int]) -> None:
    person = rng.choice(["meera", "vikram", "sam"])
    try:
        if rng.random() < 0.3:
            for request in admin.query("SELECT PurchaseRequestId AS id FROM maint.PurchaseRequest WHERE ReceivedAt IS NULL"):
                app.call("ReceiveParts", person=person, PurchaseRequestId=request["id"])
        elif orders:
            status = rng.choice(["approved", "started", "done", "cancelled"])
            app.call("SetStatus", person=person, WorkOrderId=rng.choice(orders), Status=status, ApprovedBy=person if status == "approved" else None)
    except Refused:
        pass


def play(setup: str, calls: int) -> tuple[int, Counter[str], Counter[str]]:
    rng = random.Random(2026)
    bench = Bench(setup, 0)
    fill_demo(bench.settings, TODAY)
    app = SqlServer(bench.settings.app)
    skus = [row["Sku"] for row in bench.admin.query("SELECT Sku FROM maint.Part ORDER BY Sku")]
    orders: list[int] = []
    accepted = 0
    refusals: Counter[str] = Counter()
    for n in range(calls):
        result, refused = use(bench.db, *random_call(rng, skus, orders))
        if "error" not in result:
            accepted += 1
            if result["work_order_id"] not in orders:
                orders = [*orders[-30:], result["work_order_id"]]  # mostly recent orders, or it would only meet closed ones
        elif refused:
            refusals[result["error"].split(" 1")[0].split(":")[0]] += 1
        if n % 4 == 0:
            person_steps_in(rng, app, bench.admin, orders)
    bench.telemetry.close()
    return accepted, refusals, broken_rules(bench.admin)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--calls", type=int, default=5000)
    calls = parser.parse_args().calls
    results = {setup: play(setup, calls) for setup in SETUPS}
    print(f"### {calls:,} random tool calls\n\n| | Without rules in the database | With them |\n|---|---:|---:|")
    print(f"| Calls that changed something | {results['prompt'][0]:,} | {results['database'][0]:,} |")
    for rule in CHECKS:
        print(f"| Broken: {rule} | {results['prompt'][2][rule]:,} | {results['database'][2][rule]:,} |")
    print()
    if results["database"][2] or not results["prompt"][2]:
        sys.exit("The rules did not hold, or the check found nothing without them.")


if __name__ == "__main__":
    main()
