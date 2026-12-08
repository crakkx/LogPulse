"""Day 2 — Correlation, Prediction, Recommendation and Advisor agents.

Day 2 never re-parses or re-detects. It reads the artifacts a finished Day 1 run wrote to
``data/analysis/<analysis_run_id>/`` and writes its own outputs into
``data/analysis/<analysis_run_id>/day2/``. No new database tables are used, so it works the
same on SQLite and PostgreSQL.
"""
