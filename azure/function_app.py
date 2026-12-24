"""The scheduled jobs for Azure SQL Database, which has no SQL Server Agent: timers call the same procedures."""

import logging
import os

import azure.functions as func
import mssql_python

app = func.FunctionApp()


def run(procedure: str) -> None:
    connection = mssql_python.connect(os.environ["MILLWRIGHT_JOBS_SQLSERVER"], autocommit=True)
    try:
        changed = connection.cursor().execute(f"EXEC maint.{procedure}").fetchone()
        logging.info("%s changed %s orders", procedure, changed[0])
    finally:
        connection.close()


@app.timer_trigger(schedule="0 0 2 * * *", arg_name="timer")
def preventive_orders(timer: func.TimerRequest) -> None:
    run("JobPreventiveOrders")


@app.timer_trigger(schedule="0 */15 * * * *", arg_name="timer")
def cancel_stale_proposals(timer: func.TimerRequest) -> None:
    run("JobCancelStaleProposals")


@app.timer_trigger(schedule="0 0 * * * *", arg_name="timer")
def escalate_overdue(timer: func.TimerRequest) -> None:
    run("JobEscalateOverdue")
