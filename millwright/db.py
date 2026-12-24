"""Access to the two databases. Python reaches SQL Server through stored procedures and views only."""

from __future__ import annotations

import random
import time
from contextlib import closing
from typing import Any

import mssql_python
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

Row = dict[str, Any]


class Refused(Exception):
    """A database rule said no. The message says why, in words for people and for the agent."""


class NotFound(Refused):
    pass


# What a violated constraint means. Triggers bring their own message.
CONSTRAINTS = {
    "CK_Part_Stock": "There is not enough of that part in stock.",
    "UX_WorkOrder_OneOpen": "This machine already has an open order for this fault.",
    "CK_WorkOrder_Status": "There is no such status.",
    "CK_WorkOrderPart_Quantity": "A quantity has to be at least 1.",
    "FK_WorkOrder_Technician": "There is no such technician.",
}
DEADLOCK = 1205


def _translate(e: mssql_python.Error) -> Exception:
    number = getattr(e, "native_error", None) or 0
    text = str(getattr(e, "ddbc_error", e)).rsplit("]", 1)[-1].strip()
    if number == 50404:
        return NotFound(text)
    if 51000 <= number < 52000:
        return Refused(text)
    if number in (547, 2601, 2627):
        for name, meaning in CONSTRAINTS.items():
            if name in str(e):
                return Refused(meaning)
    if number == 229:
        return Refused("This login may not do that.")
    return e


class SqlServer:
    """One login on SQL Server. The driver pools the connections."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def call(self, procedure: str, person: str | None = None, **params: Any) -> list[Row]:
        """Runs maint.<procedure>. `person` is who it is done for, as the audit trail and the rules see it."""
        arguments = ", ".join(f"@{name} = ?" for name in params)
        return self._run(f"EXEC maint.{procedure} {arguments}", list(params.values()), person)

    def query(self, sql: str, *params: Any) -> list[Row]:
        return self._run(sql, list(params), None)

    def _run(self, sql: str, params: list[Any], person: str | None) -> list[Row]:
        for attempt in range(5):
            try:
                with closing(mssql_python.connect(self._dsn, autocommit=True)) as connection:
                    cursor = connection.cursor()
                    # Always set, so that a pooled connection cannot carry over the last person.
                    cursor.execute("EXEC sys.sp_set_session_context N'person', ?", [person])
                    cursor.execute(sql, params)
                    while cursor.description is None:
                        if not cursor.nextset():
                            return []
                    columns = [column[0] for column in cursor.description]
                    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
            except mssql_python.Error as e:
                # SQL Server rolled the victim back completely, so running it again is safe.
                if getattr(e, "native_error", None) == DEADLOCK and attempt < 4:
                    time.sleep(random.uniform(0, 0.05 * 2**attempt))
                    continue
                translated = _translate(e)
                if translated is e:
                    raise
                raise translated from e
        raise AssertionError("unreachable")


class Postgres:
    def __init__(self, dsn: str, size: int = 10) -> None:
        self.pool = ConnectionPool(dsn, min_size=1, max_size=size, open=True,
                                   kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0})

    def query(self, sql: str, params: Any = None) -> list[Row]:
        with self.pool.connection() as connection:
            cursor = connection.execute(sql, params)
            return cursor.fetchall() if cursor.description else []  # type: ignore[return-value]

    def close(self) -> None:
        self.pool.close()
