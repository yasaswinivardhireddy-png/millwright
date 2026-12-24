"""Creates and updates both databases, and fills the demo factory."""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import secrets
from contextlib import closing
from functools import lru_cache
from pathlib import Path

import mssql_python
import psycopg
from langgraph.checkpoint.postgres import PostgresSaver

from .config import Settings
from .faults import BASELINES

SQL = Path(__file__).resolve().parent.parent / "sql"
SCHEMA = ["01_tables.sql", "02_bookkeeping.sql", "03_procedures.sql", "04_jobs.sql"]
RULES = "05_rules.sql"

PEOPLE = [("meera", "Meera (planner)", 5000), ("vikram", "Vikram (plant manager)", 50000), ("sam", "Sam (visitor)", 0)]


def connect_as_admin(settings: Settings, database: str | None = None) -> mssql_python.Connection:
    return mssql_python.connect(settings.admin(database), autocommit=True)


def run_script(cursor: mssql_python.Cursor, name: str, **values: str) -> None:
    text = (SQL / "sqlserver" / name).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    for batch in re.split(r"^GO\s*$", text, flags=re.MULTILINE):
        if batch.strip():
            cursor.execute(batch)
            while cursor.nextset():
                pass


def migrate_sqlserver(settings: Settings, rules: bool = True) -> None:
    """`rules=False` leaves out the rule triggers. Only the evaluation does that."""
    with closing(connect_as_admin(settings, "master")) as connection:
        cursor = connection.cursor()
        # Row versioning (the default on Azure SQL): reads see committed data without waiting for writers.
        cursor.execute("DECLARE @name sysname = ?, @sql nvarchar(400); IF DB_ID(@name) IS NULL BEGIN "
                       "SET @sql = N'CREATE DATABASE ' + QUOTENAME(@name); EXEC (@sql); END; "
                       "IF EXISTS (SELECT 1 FROM sys.databases WHERE name = @name AND is_read_committed_snapshot_on = 0) BEGIN "
                       "SET @sql = N'ALTER DATABASE ' + QUOTENAME(@name) + N' SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE'; "
                       "EXEC (@sql); END",
                       [settings.database])
    with closing(connect_as_admin(settings)) as connection:
        cursor = connection.cursor()
        cursor.execute("IF OBJECT_ID('dbo.Migration') IS NULL CREATE TABLE dbo.Migration "
                       "(Name varchar(100) PRIMARY KEY, AppliedAt datetime2 NOT NULL DEFAULT SYSUTCDATETIME())")
        cursor.execute("SELECT Name FROM dbo.Migration")
        applied = {row[0] for row in cursor.fetchall()}
        for name in [*SCHEMA, *([RULES] if rules else [])]:
            if name not in applied:
                run_script(cursor, name)
                cursor.execute("INSERT dbo.Migration (Name) VALUES (?)", [name])
        for role, password in (("app", settings.app_password), ("agent", settings.agent_password)):
            login = f"{settings.database}_{role}"
            cursor.execute(
                """
                DECLARE @login sysname = ?, @password nvarchar(120) = ?, @role sysname = ?, @sql nvarchar(max);
                SET @sql = CASE WHEN SUSER_ID(@login) IS NULL THEN N'CREATE' ELSE N'ALTER' END
                    + N' LOGIN ' + QUOTENAME(@login) + N' WITH PASSWORD = ' + QUOTENAME(@password, '''') + N';'
                    + CASE WHEN USER_ID(@login) IS NULL THEN N'CREATE USER ' + QUOTENAME(@login) + N' FOR LOGIN ' + QUOTENAME(@login)
                           + N'; ALTER ROLE ' + QUOTENAME(@role) + N' ADD MEMBER ' + QUOTENAME(@login) + N';' ELSE N'' END;
                EXEC (@sql);
                """,
                [login, password, f"maintenance_{role}"],
            )


def install_agent_jobs(settings: Settings) -> None:
    with closing(connect_as_admin(settings)) as connection:
        run_script(connection.cursor(), "07_agent_jobs.sql", database=settings.database)


def migrate_postgres(dsn: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as connection:
        if connection.execute("SELECT to_regclass('agent.run')").fetchone() == (None,):
            for name in ("01_tables.sql", "02_functions.sql"):
                connection.execute((SQL / "postgres" / name).read_bytes())
        connection.execute("CALL telemetry.maintain_partitions()")
        # pg_cron lives in one database of a server, the one it is configured for.
        if connection.execute("SELECT current_setting('cron.database_name', true) = current_database()").fetchone() == (True,):
            connection.execute((SQL / "postgres" / "03_cron_jobs.sql").read_bytes())
    with PostgresSaver.from_conn_string(dsn) as saver:
        saver.setup()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()}"


@lru_cache
def _demo_password_hash(password: str) -> str:
    return hash_password(password)  # slow on purpose, so once is enough for the demo people


def fill_demo(settings: Settings, today: dt.date | None = None) -> None:
    today = today or dt.datetime.now(dt.UTC).date()
    password = os.environ.get("MILLWRIGHT_DEMO_PASSWORD", "millwright-demo")
    with closing(connect_as_admin(settings)) as connection:
        cursor = connection.cursor()
        run_script(cursor, "06_demo.sql", today=today.isoformat())
        cursor.execute("DELETE maint.Person")
        for login, name, limit in PEOPLE:
            cursor.execute("INSERT maint.Person VALUES (?, ?, ?, ?)", [login, name, _demo_password_hash(password), limit])
        cursor.execute("SELECT Tag FROM maint.Asset ORDER BY Tag")
        assets = [row[0] for row in cursor.fetchall()]
    with psycopg.connect(settings.postgres, autocommit=True) as pg:
        pg.execute("TRUNCATE telemetry.reading, telemetry.baseline, telemetry.alarm, agent.run, agent.step RESTART IDENTITY")
        pg.cursor().executemany("INSERT INTO telemetry.baseline (asset, metric, mean, sd) VALUES (%s, %s, %s, %s)",
                                [(asset, metric, mean, sd) for asset in assets for metric, (mean, sd) in BASELINES.items()])
