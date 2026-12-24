"""Checks that the databases' own schedulers run our jobs. Needs the containers: LocalDB has no Agent."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any

from millwright.config import Settings
from millwright.db import Postgres, SqlServer

settings = Settings()
admin, telemetry = SqlServer(settings.admin()), Postgres(settings.postgres)


def wait_for(what: str, check: Callable[[], Any], seconds: int = 90) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            print(f"ok    {what}")
            return
        time.sleep(1)
    sys.exit(f"FAIL  {what}")


def agent_job_succeeded(name: str) -> Any:
    return admin.query("SELECT 1 AS ok FROM msdb.dbo.sysjobhistory h JOIN msdb.dbo.sysjobs j ON j.job_id = h.job_id "
                       "WHERE j.name = ? AND h.step_id = 0 AND h.run_status = 1", name)


def cron_job_succeeded(job_id: int) -> Any:
    return telemetry.query("SELECT 1 FROM cron.job_run_details WHERE jobid = %s AND status = 'succeeded'", [job_id])


# SQL Server Agent: start each job now instead of waiting for its schedule.
jobs = [row["name"] for row in admin.query("SELECT name FROM msdb.dbo.sysjobs WHERE name LIKE 'millwright:%' AND enabled = 1 ORDER BY name")]
assert len(jobs) == 3, jobs
admin.query("UPDATE maint.Asset SET LastServicedOn = DATEADD(day, -ServiceEveryDays, SYSUTCDATETIME()) WHERE Tag = 'CONV-02'")
for job in jobs:
    admin.query("EXEC msdb.dbo.sp_start_job @job_name = ?", job)
    wait_for(f"SQL Server Agent ran '{job}'", lambda job=job: agent_job_succeeded(job))
assert admin.query("SELECT CreatedBy FROM maint.OrderView WHERE Asset = 'CONV-02' AND Fault = 'service'") == [{"CreatedBy": "system"}]
print("ok    the preventive job opened a service order for CONV-02")

# pg_cron: run both jobs every other second for a moment, then put the real schedule back.
schedules = telemetry.query("SELECT jobid, jobname, schedule FROM cron.job ORDER BY jobid")
assert {row["jobname"] for row in schedules} == {"partitions", "baselines"}, schedules
for row in schedules:
    telemetry.query("SELECT cron.alter_job(%s, schedule => '2 seconds')", [row["jobid"]])
    wait_for(f"pg_cron ran '{row['jobname']}'", lambda row=row: cron_job_succeeded(row["jobid"]))
    telemetry.query("SELECT cron.alter_job(%s, schedule => %s)", [row["jobid"], row["schedule"]])
telemetry.close()
