#!/usr/bin/env python3
"""Day 2 CLI: correlate, predict, recommend (and optionally ask the advisor) on top of a Day 1 run.

Usage:
    # Day 2 on the most recent finished Day 1 run:
    python scripts/demo_day2_analysis.py

    # Day 2 on a specific Day 1 run (folder name under data/analysis/):
    python scripts/demo_day2_analysis.py --analysis-run-id <id>

    # Full pipeline in one go: raw log -> Day 1 -> Day 2
    python scripts/demo_day2_analysis.py --input data/raw/openstack_normal1.log --run-id e2e_demo

    # Ask the advisor afterwards:
    python scripts/demo_day2_analysis.py --ask "Why is nova-compute failing?"
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.day2.advisor_agent import ask_advisor  # noqa: E402
from app.day2.artifacts import day1_run_dir, list_day1_runs  # noqa: E402
from app.day2.workflow import run_day2  # noqa: E402


def _run_day1(args) -> str:
    # sqlite_safe.py only changes SQLite connection settings (WAL + immediate transactions);
    # it is a no-op on PostgreSQL. It runs the unmodified Day 1 script.
    cmd = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "sqlite_safe.py"),
        str(REPO_ROOT / "scripts" / "demo_day1_analysis.py"),
        "--input",
        str(args.input),
        "--run-id",
        args.run_id,
    ]
    if args.no_llm:
        cmd.append("--no-llm")
    print(f"[day1] {' '.join(cmd)}", file=sys.stderr)
    started = time.time()
    print("[day1] parsing + Day 1 agents running (this can take several minutes for large files; output appears at the end)...", file=sys.stderr)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        # The Day 1 script can crash while *printing* its final summary (naive vs aware datetime
        # subtraction on SQLite) after all artifacts were already written. Recover that run.
        for r in list_day1_runs():
            if r.get("run_id") == args.run_id and datetime.fromisoformat(r["modified_at"]).timestamp() >= started - 1:
                print(f"[day1] script exited with an error after finishing; using run {r['analysis_run_id']}", file=sys.stderr)
                return str(r["analysis_run_id"])
        print(proc.stdout[-3000:], proc.stderr[-3000:], file=sys.stderr)
        raise SystemExit("Day 1 failed; see output above.")
    out = proc.stdout
    data = json.loads(out[out.index("{"):])
    run_id = data.get("analysis_run_id") or data.get("id")
    if not run_id:
        raise SystemExit("Could not read analysis_run_id from Day 1 output.")
    return str(run_id)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--analysis-run-id", default=None, help="Day 1 run folder name under data/analysis/")
    p.add_argument("--input", type=Path, default=None, help="Raw log file: run Day 1 first, then Day 2")
    p.add_argument("--run-id", default="day2_e2e", help="Label for the Day 1 run when --input is used")
    p.add_argument("--horizon", type=int, default=None, help="Prediction horizon in windows (default 3)")
    p.add_argument("--gap-seconds", type=float, default=None, help="Max time gap to link anomalies (default 2x largest window)")
    p.add_argument("--no-llm", action="store_true", help="Skip all LLM calls (deterministic text)")
    p.add_argument("--ask", default=None, help="Ask the advisor a question after Day 2 runs")
    p.add_argument("--as-of", default=None, help="Replay: only use data up to this ISO timestamp, then score what happened next")
    args = p.parse_args()

    if args.input:
        run_id = _run_day1(args)
    elif args.analysis_run_id:
        run_id = args.analysis_run_id
    else:
        runs = list_day1_runs()
        if not runs:
            raise SystemExit("No finished Day 1 run found. Run scripts/demo_day1_analysis.py first, or pass --input.")
        run_id = runs[0]["analysis_run_id"]
        print(f"[day2] using latest Day 1 run {run_id} ({runs[0]['dataset']}/{runs[0]['run_id']})", file=sys.stderr)

    cfg = {}
    if args.horizon:
        cfg["horizon_windows"] = args.horizon
    if args.gap_seconds:
        cfg["gap_seconds"] = args.gap_seconds
    print(f"[day2] correlation + prediction + recommendation + evidence review on {run_id} ...", file=sys.stderr)
    summary = run_day2(run_id, use_llm=not args.no_llm, config=cfg, as_of=args.as_of)

    acts = {a["recommendation_id"]: a for a in (summary["recommendation"].get("recommendations") or [])}
    out = {
        "analysis_run_id": run_id,
        "headline": summary["headline"],
        "executive_summary": summary["executive_summary"],
        "top_incidents": [
            {k: i[k] for k in ("incident_id", "title", "severity", "correlation_confidence", "start", "services")}
            for i in (summary["correlation"].get("incidents") or [])[:5]
        ],
        "service_risk": [
            {k: r[k] for k in ("service", "risk_level", "risk_score", "prediction_type", "why")}
            for r in (summary["prediction"].get("service_risk") or [])[:5]
        ],
        "predictions": [
            {k: p[k] for k in ("prediction_id", "affected_service", "prediction_type", "predicted_issue", "risk_level")}
            for p in (summary["prediction"].get("predictions") or [])[:5]
        ],
        "top_action_plans": [
            {"priority": pl["priority"], "summary": pl["summary"], "first_action": acts[pl["action_ids"][0]]["action"] if pl["action_ids"] else None}
            for pl in (summary["recommendation"].get("plans") or [])[:5]
        ],
        "evidence_review": (summary.get("validation") or {}).get("status_counts"),
        "replay": summary.get("replay"),
        "report": str(day1_run_dir(run_id) / "day2" / (f"replay_{args.as_of.replace(':', '-')}" if args.as_of else "") / "day2_summary.md"),
    }
    if args.ask:
        out["advisor"] = ask_advisor(run_id, args.ask, use_llm=not args.no_llm)
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
