"""Runs the agent for every alarm. Start as many workers as you like; they share the queue in PostgreSQL."""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
from typing import Any

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.types.json import Jsonb

from .agent import build_agent, first_state
from .config import Settings
from .db import Postgres, SqlServer
from .llm import Model
from .tools import Databases

log = logging.getLogger("millwright.worker")

LEASE = "10 minutes"  # a run whose worker died is picked up by another after this long
MAX_ATTEMPTS = 3

CLAIM = f"""
UPDATE agent.run r SET status = 'running', attempts = attempts + 1, leased_until = now() + interval '{LEASE}'
FROM telemetry.alarm a
WHERE a.alarm_id = r.alarm_id AND r.run_id = (
    SELECT run_id FROM agent.run
    WHERE status IN ('queued', 'decided') OR (status = 'running' AND leased_until < now())
    ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
RETURNING r.run_id, r.attempts, r.decision, a.asset, a.metric, round(a.value::numeric, 1)::float AS value,
          round(a.mean::numeric, 1)::float AS normal
"""


class Worker:
    def __init__(self, settings: Settings, model: Model, today: dt.date | None = None) -> None:
        self._postgres = settings.postgres
        self._telemetry = Postgres(settings.postgres)
        self._db = Databases(SqlServer(settings.agent), self._telemetry)
        self._model = model
        self._today = today

    def run_one(self) -> bool:
        """Takes one run from the queue as far as it goes. False if there was none."""
        claimed = self._telemetry.query(CLAIM)
        if not claimed:
            return False
        run = claimed[0]
        run_id = run["run_id"]
        try:
            self._advance(run)
        except Exception as e:
            log.exception("run %s failed", run_id)
            final = run["attempts"] >= MAX_ATTEMPTS
            self._telemetry.query(
                "UPDATE agent.run SET status = %s, leased_until = now() + interval '5 seconds', summary = %s, "
                "finished_at = CASE WHEN %s THEN now() END WHERE run_id = %s",
                ["failed" if final else "running", f"The agent failed: {type(e).__name__}. A planner has to look at this alarm.", final, run_id])
        return True

    def _advance(self, run: dict[str, Any]) -> None:
        run_id = run["run_id"]

        def observe(tool: str, given: dict[str, Any], result: Any, refused: bool) -> None:
            self._telemetry.query(
                "INSERT INTO agent.step (run_id, n, tool, input, output, refused) "
                "SELECT %(run)s, count(*) + 1, %(tool)s, %(input)s, %(output)s, %(refused)s FROM agent.step WHERE run_id = %(run)s",
                {"run": run_id, "tool": tool, "input": Jsonb(given), "output": Jsonb(result), "refused": refused})

        with PostgresSaver.from_conn_string(self._postgres) as saver:
            agent = build_agent(self._model, self._db, saver, observe)
            config = {"configurable": {"thread_id": str(run_id)}}
            saved = agent.get_state(config)
            if saved.interrupts and run["decision"]:
                step: Any = Command(resume=run["decision"])
            elif saved.next:
                step = None  # carry on from the last checkpoint
            else:
                alarm = {key: run[key] for key in ("asset", "metric", "value", "normal")}
                step = first_state(alarm, self._today or dt.datetime.now(dt.UTC).date())
            agent.invoke(step, config)
            state = agent.get_state(config)

        waits = bool(state.interrupts)
        summary = state.values.get("summary")
        self._telemetry.query(
            "UPDATE agent.run SET status = %s, work_order_id = %s, summary = %s, decision = NULL, leased_until = NULL, "
            "finished_at = CASE WHEN %s THEN NULL ELSE now() END WHERE run_id = %s",
            ["waiting" if waits else "done" if summary else "failed", state.values.get("order_id"),
             summary or "The agent stopped without a result. A planner has to look at this alarm.", waits, run_id])

    def collect_decisions(self) -> None:
        """Wakes the runs whose order a person, or the clean-up job, has decided on. The maintenance
        database is the only record of a decision, so there is nothing to keep in step with it."""
        waiting = self._telemetry.query("SELECT work_order_id FROM agent.run WHERE status = 'waiting'")
        if waiting:
            orders = json.dumps([run["work_order_id"] for run in waiting])
            for decision in self._db.maintenance.call("Decisions", Orders=orders):
                self._telemetry.query("UPDATE agent.run SET status = 'decided', decision = %s WHERE work_order_id = %s AND status = 'waiting'",
                                      [Jsonb(decision), decision["work_order_id"]])

    def run_forever(self, stop: threading.Event) -> None:
        log.info("waiting for alarms")
        with psycopg.connect(self._postgres, autocommit=True) as listener:
            listener.execute("LISTEN agent_run")
            while not stop.is_set():
                self.collect_decisions()
                if not self.run_one():
                    # Wakes at once for a new alarm; the timeout finds runs whose worker died.
                    for _ in listener.notifies(timeout=5, stop_after=1):
                        pass

    def close(self) -> None:
        self._telemetry.close()
