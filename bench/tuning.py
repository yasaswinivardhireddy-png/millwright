"""Before and after for the two things that get slow as the tables grow.

    SQL Server  a machine's history and its repeat faults, the first thing the agent reads
    PostgreSQL  removing a day of old readings, which happens every night

Usage: python -m bench.tuning [--orders 1000000] [--readings 10000000]
Uses databases of its own and drops them afterwards.
"""

from __future__ import annotations

import argparse
import statistics
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from typing import Any

import mssql_python
import psycopg

from millwright.config import Settings
from millwright.migrate import fill_demo, migrate_postgres, migrate_sqlserver

NAME = "millwright_bench"


def median_ms(run: Callable[[int], Any], times: int = 15) -> float:
    run(0)
    taken = []
    for n in range(times):
        start = time.perf_counter()
        run(n)
        taken.append((time.perf_counter() - start) * 1000)
    return statistics.median(taken)


def sql_server(settings: Settings, orders: int) -> tuple[float, float]:
    with closing(mssql_python.connect(settings.admin(), autocommit=True)) as connection:
        cursor = connection.cursor()
        cursor.execute("ALTER TABLE maint.WorkOrder DISABLE TRIGGER ALL")
        cursor.execute("INSERT maint.Asset (Tag, Kind, Area, SafetyCritical, ServiceEveryDays, LastServicedOn) "
                       "SELECT CONCAT('X-', value), 'pump', N'Bench', 0, 90, '2026-01-01' FROM GENERATE_SERIES(1, 1991)")
        cursor.execute("INSERT maint.WorkOrder WITH (TABLOCK) (AssetId, Fault, Status, StopsMachine, DueOn, Notes, CreatedBy, ClosedAt) "
                       "SELECT a.AssetId, CHOOSE(1 + value % 6, 'bearing_wear', 'seal_leak', 'clogged_filter', 'coolant_loss', 'belt_slip', "
                       "'service'), "
                       "'done', 0, '2026-01-01', N'Replaced and tested. No further findings.', N'imported', "
                       "DATEADD(minute, -value, '2026-12-01') FROM GENERATE_SERIES(1, ?) s "
                       "JOIN (SELECT AssetId, ROW_NUMBER() OVER (ORDER BY AssetId) AS n FROM maint.Asset) a "
                       "ON a.n = 1 + CAST(value AS bigint) * 7919 % 2000",
                       [orders])
        cursor.execute("UPDATE STATISTICS maint.WorkOrder")

        def history(n: int) -> Any:
            cursor.execute("EXEC maint.AssetHistory @Asset = ?", [f"X-{1 + n * 37}"])
            return cursor.fetchall()

        tuned = median_ms(history)
        cursor.execute("DROP INDEX IX_WorkOrder_Asset ON maint.WorkOrder")
        return median_ms(history), tuned


def postgres(dsn: str, readings: int) -> tuple[float, float]:
    """Removing one of two days: DELETE from one big table, or dropping that day's partition."""
    with psycopg.connect(dsn, autocommit=True) as pg:
        pg.execute("ALTER TABLE telemetry.reading DISABLE TRIGGER reading_raise_alarms")
        pg.execute("CREATE TABLE plain (asset text, metric text, at timestamptz, value double precision, "
                   "PRIMARY KEY (asset, metric, at) INCLUDE (value))")
        for table in ("plain", "telemetry.reading"):
            pg.execute(f"INSERT INTO {table} SELECT 'X-' || n % 500, (ARRAY['pressure', 'current', 'vibration', 'temperature'])[1 + n / 500 % 4], "
                       f"date_trunc('day', now()) - interval '1 day' + n * (interval '47 hours' / {readings}), random() "
                       f"FROM generate_series(1, {readings}) n")
        pg.execute("VACUUM ANALYZE")

        def seconds(sql: str) -> float:
            start = time.perf_counter()
            pg.execute(sql)
            return time.perf_counter() - start

        deleted = seconds("DELETE FROM plain WHERE at < date_trunc('day', now())")
        dropped = seconds("CALL telemetry.maintain_partitions(keep_days => 0)")
        left = [pg.execute(f"SELECT count(*) FROM {table}").fetchone() for table in ("plain", "telemetry.reading")]
        assert left[0] == left[1], left
        return deleted, dropped

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--orders", type=int, default=1_000_000)
    parser.add_argument("--readings", type=int, default=10_000_000)
    args = parser.parse_args()
    base = Settings()
    settings = replace(base, database=NAME, postgres=psycopg.conninfo.make_conninfo(base.postgres, dbname=NAME))
    with psycopg.connect(psycopg.conninfo.make_conninfo(base.postgres, dbname="postgres"), autocommit=True) as pg:
        pg.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
        pg.execute(f"CREATE DATABASE {NAME}")
        migrate_sqlserver(settings)
        migrate_postgres(settings.postgres)
        fill_demo(settings)
        before_mssql, after_mssql = sql_server(settings, args.orders)
        before_pg, after_pg = postgres(settings.postgres, args.readings)
        pg.execute(f"DROP DATABASE {NAME} WITH (FORCE)")
    with closing(mssql_python.connect(settings.admin("master"), autocommit=True)) as connection:
        connection.cursor().execute(f"ALTER DATABASE {NAME} SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE {NAME}")
    print("| | Before | After | What changed |\n|---|---:|---:|---|")
    print(f"| SQL Server: a machine's history out of {args.orders:,} orders (median of 15) | {before_mssql:.1f} ms | {after_mssql:.1f} ms "
          "| An index in the order the procedure reads |")
    print(f"| PostgreSQL: removing one of two days, {args.readings:,} readings in all | {before_pg:.1f} s | {after_pg:.2f} s "
          "| Daily partitions: drop one instead of deleting its rows |")

if __name__ == "__main__":
    main()
