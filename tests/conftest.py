"""The tests use real databases: rules that live in SQL Server can only be tested in SQL Server.

`docker compose up -d --wait sqlserver postgres` starts both, and .env.example has the settings.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace

import psycopg
import pytest

from millwright.config import Settings
from millwright.db import Postgres, SqlServer
from millwright.migrate import connect_as_admin, fill_demo, migrate_postgres, migrate_sqlserver
from millwright.tools import Databases

TODAY = dt.date(2026, 12, 1)


def with_database(dsn: str, name: str) -> str:
    return psycopg.conninfo.make_conninfo(dsn, dbname=name)


@pytest.fixture(scope="session")
def settings() -> Settings:
    base = Settings()
    s = replace(base, database=f"{base.database}_test", postgres=with_database(base.postgres, "millwright_test"))
    with closing(connect_as_admin(s, "master")) as connection:
        connection.cursor().execute(
            f"IF DB_ID('{s.database}') IS NOT NULL BEGIN ALTER DATABASE {s.database} SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
            f"DROP DATABASE {s.database}; END")
    with psycopg.connect(with_database(base.postgres, "postgres"), autocommit=True) as pg:
        pg.execute("DROP DATABASE IF EXISTS millwright_test WITH (FORCE)")
        pg.execute("CREATE DATABASE millwright_test")
    migrate_sqlserver(s)
    migrate_postgres(s.postgres)
    return s


@pytest.fixture(autouse=True)
def demo(settings: Settings) -> None:
    fill_demo(settings, TODAY)


@pytest.fixture
def admin(settings: Settings) -> SqlServer:
    return SqlServer(settings.admin())


@pytest.fixture
def app(settings: Settings) -> SqlServer:
    return SqlServer(settings.app)


@pytest.fixture
def agent(settings: Settings) -> SqlServer:
    return SqlServer(settings.agent)


@pytest.fixture
def telemetry(settings: Settings) -> Iterator[Postgres]:
    pg = Postgres(settings.postgres, size=4)
    yield pg
    pg.close()


@pytest.fixture
def dbs(agent: SqlServer, telemetry: Postgres) -> Databases:
    return Databases(agent, telemetry)
