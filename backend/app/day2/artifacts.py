"""Load a finished Day 1 run's artifacts (format-agnostic: only the canonical Day 1 outputs are used)."""
import csv
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pyarrow.parquet as pq

from app.core.config import get_settings


class Day1RunNotFound(FileNotFoundError):
    """Raised when a Day 1 run folder or its required artifacts are missing."""


def to_epoch(ts: Any) -> Optional[float]:
    """Parse an ISO-ish timestamp string to epoch seconds (naive values treated as UTC)."""
    if ts is None or ts == "":
        return None
    if isinstance(ts, (int, float)):
        return float(ts)
    s = str(ts).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.fromisoformat(s.replace(" ", "T"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def from_epoch(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).replace(tzinfo=None).isoformat()


def parse_json_list(value: Any) -> List[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(v) for v in value if v not in (None, "", "-")]
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return [str(value)]
    if isinstance(parsed, list):
        return [str(v) for v in parsed if v not in (None, "", "-")]
    return [str(parsed)] if parsed not in (None, "", "-") else []


@dataclass
class Day1Run:
    analysis_run_id: str
    run_dir: Path
    summary: Dict[str, Any]
    verified_anomalies: List[Dict[str, Any]]
    unresolved_anomalies: List[Dict[str, Any]]
    evidence: Dict[str, List[Dict[str, Any]]]
    window_rows: List[Dict[str, Any]]
    enriched_path: Optional[Path]
    parsed_csv_path: Optional[Path]
    templates: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def dataset(self) -> str:
        return str((self.summary.get("dataset_overview") or {}).get("dataset") or "unknown")

    @property
    def day1_run_label(self) -> str:
        return str((self.summary.get("dataset_overview") or {}).get("run_id") or "")

    @property
    def all_anomalies(self) -> List[Dict[str, Any]]:
        return list(self.verified_anomalies) + list(self.unresolved_anomalies)

    @property
    def day2_dir(self) -> Path:
        d = self.run_dir / "day2"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def read_enriched(self, columns: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Read enriched Day 1 log rows (cached per column set, since several agents reuse them)."""
        if not self.enriched_path or not self.enriched_path.exists():
            return []
        key = tuple(columns or [])
        cache = self.__dict__.setdefault("_enriched_cache", {})
        if key not in cache:
            table = pq.read_table(self.enriched_path)
            if columns:
                keep = [c for c in columns if c in table.schema.names]
                table = table.select(keep)
            cache[key] = table.to_pylist()
        return cache[key]

    def cutoff(self, as_of: str) -> "Day1Run":
        """Replay view: only data at or before ``as_of`` is visible (anomalies, windows, logs, evidence)."""
        t = to_epoch(as_of)
        if t is None:
            raise ValueError(f"Invalid as_of timestamp: {as_of}")

        def keep_anomaly(a: Dict[str, Any]) -> bool:
            s = to_epoch(a.get("window_start"))
            return s is not None and s <= t

        view = Day1Run(
            analysis_run_id=self.analysis_run_id,
            run_dir=self.run_dir,
            summary=self.summary,
            verified_anomalies=[a for a in self.verified_anomalies if keep_anomaly(a)],
            unresolved_anomalies=[a for a in self.unresolved_anomalies if keep_anomaly(a)],
            evidence={k: [e for e in v if (to_epoch(e.get("timestamp")) or 0) <= t] for k, v in self.evidence.items()},
            window_rows=[r for r in self.window_rows if (to_epoch(r.get("window_end")) or float("inf")) <= t],
            enriched_path=self.enriched_path,
            parsed_csv_path=self.parsed_csv_path,
            templates=self.templates,
        )
        parent = self

        def read_enriched(columns: Optional[List[str]] = None) -> List[Dict[str, Any]]:
            cols = list(columns or [])
            extra = "timestamp" not in cols and bool(cols)
            rows = parent.read_enriched(cols + (["timestamp"] if extra else []) if cols else None)
            out = [r for r in rows if (to_epoch(r.get("timestamp")) or float("inf")) <= t]
            if extra:
                out = [{k: v for k, v in r.items() if k != "timestamp"} for r in out]
            return out

        view.read_enriched = read_enriched  # type: ignore[method-assign]
        view.read_ground_truth = lambda: {  # type: ignore[method-assign]
            "available": parent.read_ground_truth()["available"],
            "rows": [g for g in parent.read_ground_truth()["rows"] if g["epoch"] is not None and g["epoch"] <= t],
        }
        view.__dict__["as_of"] = as_of
        return view

    def read_ground_truth(self) -> Dict[str, Any]:
        """Return per-log ground-truth labels if the source dataset carries them (e.g. BGL), else empty."""
        if not self.parsed_csv_path or not self.parsed_csv_path.exists():
            return {"available": False, "rows": []}
        rows: List[Dict[str, Any]] = []
        with self.parsed_csv_path.open("r", encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                gt = (r.get("ground_truth") or "").strip()
                if gt in ("0", "1"):
                    rows.append(
                        {
                            "service": r.get("service") or "",
                            # Same field Day 1 windows are built from, so epochs line up.
                            "epoch": to_epoch(r.get("timestamp")),
                            "label": int(gt),
                            "label_code": r.get("label_code") or "",
                        }
                    )
        return {"available": bool(rows), "rows": rows}


def day1_run_dir(analysis_run_id: str) -> Path:
    settings = get_settings()
    safe_id = Path(str(analysis_run_id)).name  # no path traversal
    return settings.analysis_dir / safe_id


def list_day1_runs() -> List[Dict[str, Any]]:
    """List Day 1 run folders that have a finished day1_summary.json."""
    settings = get_settings()
    out: List[Dict[str, Any]] = []
    if not settings.analysis_dir.exists():
        return out
    for d in settings.analysis_dir.iterdir():
        summary_p = d / "day1_summary.json"
        if not d.is_dir() or not summary_p.exists():
            continue
        try:
            summary = json.loads(summary_p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        overview = summary.get("dataset_overview") or {}
        day2_p = d / "day2" / "day2_summary.json"
        out.append(
            {
                "analysis_run_id": d.name,
                "dataset": overview.get("dataset"),
                "run_id": overview.get("run_id"),
                "total_records": overview.get("total_records"),
                "verified_anomalies": len(summary.get("top_validated_anomalies") or []),
                "has_day2": day2_p.exists(),
                "modified_at": datetime.fromtimestamp(summary_p.stat().st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    out.sort(key=lambda r: r["modified_at"], reverse=True)
    return out


def load_day1_run(analysis_run_id: str) -> Day1Run:
    run_dir = day1_run_dir(analysis_run_id)
    summary_p = run_dir / "day1_summary.json"
    if not summary_p.exists():
        raise Day1RunNotFound(
            f"No finished Day 1 run at {run_dir}. Run Day 1 first (day1_summary.json is missing)."
        )
    summary = json.loads(summary_p.read_text(encoding="utf-8"))

    anomalies_p = run_dir / "anomalies.json"
    verified: List[Dict[str, Any]] = []
    unresolved: List[Dict[str, Any]] = []
    if anomalies_p.exists():
        a = json.loads(anomalies_p.read_text(encoding="utf-8"))
        verified = list(a.get("verified") or [])
        unresolved = list(a.get("unresolved") or [])
    else:
        verified = list(summary.get("top_validated_anomalies") or [])
        unresolved = list(summary.get("unresolved_findings") or [])

    evidence_p = run_dir / "evidence.json"
    evidence = json.loads(evidence_p.read_text(encoding="utf-8")) if evidence_p.exists() else {}

    features_p = run_dir / "window_features.parquet"
    window_rows = pq.read_table(features_p).to_pylist() if features_p.exists() else []

    templates_p = run_dir / "event_templates.json"
    templates: List[Dict[str, Any]] = []
    if templates_p.exists():
        try:
            raw_t = json.loads(templates_p.read_text(encoding="utf-8"))
            templates = raw_t if isinstance(raw_t, list) else list(raw_t.get("templates") or [])
        except ValueError:
            templates = []

    artifact_paths = (summary.get("day2_handoff") or {}).get("artifact_paths") or {}
    enriched_p = run_dir / "enriched_logs.parquet"
    parsed_csv = artifact_paths.get("parsed_logs_csv")
    parsed_csv_path = Path(parsed_csv) if parsed_csv else None

    return Day1Run(
        analysis_run_id=run_dir.name,
        run_dir=run_dir,
        summary=summary,
        verified_anomalies=verified,
        unresolved_anomalies=unresolved,
        evidence=evidence if isinstance(evidence, dict) else {},
        window_rows=window_rows,
        enriched_path=enriched_p if enriched_p.exists() else None,
        parsed_csv_path=parsed_csv_path,
        templates=templates,
    )
