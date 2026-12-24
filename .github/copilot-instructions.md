# Instructions for GitHub Copilot

Millwright is a maintenance agent in Python whose rules live in SQL Server.

- **Rules belong in `sql/sqlserver/05_rules.sql`,** as constraints or set-based triggers. Never add one to a
  prompt, a tool or the API only. A trigger must be right for statements that change many rows.
- **Python calls stored procedures and views.** No INSERT, UPDATE or DELETE on `maint` tables from Python.
- **A new rule needs three things:** a test in `tests/test_rules.py` through the agent's login, one past the
  procedures with the administrator's, and an independent query in `evals/violations.py`.
- **Tool results go to the model.** Keep them small and free of timestamps, or recorded evaluations stop replaying.
- **Tests run against real databases.** Do not mock SQL Server or PostgreSQL.
- Before you call something done: `uv run ruff check . && uv run mypy && uv run pytest`.
