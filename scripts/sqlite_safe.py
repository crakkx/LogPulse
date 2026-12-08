"""Run a LogPulse script or the backend server with SQLite-safe settings (no Day 1 file is edited).

Day 1 runs two agents in parallel that both write to the database. PostgreSQL (Docker) handles that;
SQLite sometimes fails with "database is locked". This wrapper turns on WAL mode + a busy timeout
and queues writers (see backend/app/day2/sqlite_guard.py). It does nothing for PostgreSQL.

From the LogPulse folder:
    python scripts/sqlite_safe.py scripts/demo_day1_analysis.py --input data/raw/openstack_normal1.log --run-id day1_check

Backend server, from the backend folder (no --reload: the reloader starts a fresh process without this fix):
    python ../scripts/sqlite_safe.py -m uvicorn app.main:app --port 8000
"""
import runpy
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.day2 import sqlite_guard  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sqlite_guard.install()
    if sys.argv[1] == "-m":  # server: web requests keep normal transactions, analysis jobs queue writes
        module = sys.argv[2]
        sys.argv = [module] + sys.argv[3:]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    else:  # a one-off script: every transaction queues its writes
        sqlite_guard.set_immediate_default(True)
        target = sys.argv[1]
        sys.argv = sys.argv[1:]
        runpy.run_path(target, run_name="__main__")
