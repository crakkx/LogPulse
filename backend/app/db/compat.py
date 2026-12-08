"""Schema compatibility check so existing local DBs get Day 2 columns cleanly at startup."""
from sqlalchemy import Engine, inspect, text

_ANALYSIS_RUNS_NEW_COLUMNS = {
    "source_analysis_run_id": "VARCHAR(36)",
    "investigation_mode": "VARCHAR(32) NOT NULL DEFAULT 'day1'",
    "cutoff_timestamp": "VARCHAR(64)",
    "correlated_incidents": "INTEGER NOT NULL DEFAULT 0",
    "predicted_risks": "INTEGER NOT NULL DEFAULT 0",
    "recommendations_count": "INTEGER NOT NULL DEFAULT 0",
}


def ensure_day2_schema(engine: Engine) -> None:
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if "analysis_runs" in tables:
        existing_cols = {c["name"] for c in insp.get_columns("analysis_runs")}
        with engine.begin() as conn:
            for col_name, col_ddl in _ANALYSIS_RUNS_NEW_COLUMNS.items():
                if col_name not in existing_cols:
                    conn.execute(text(f"ALTER TABLE analysis_runs ADD COLUMN {col_name} {col_ddl}"))
