"""Dataset exploration engine adapted from scripts/logpulse_explore.py for universal logs."""
import csv
import json
import math
import random
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.constants import CORE_METRIC_DESCRIPTIONS

REQUIRED_EXPLORE_COLUMNS = {
    "dataset",
    "run_id",
    "timestamp",
    "service",
    "component",
    "level",
    "message",
    "raw_log",
    "log_id",
    "line_number",
    "attributes",
    "resource_ids",
}

HEURISTIC_EVENT_RULES = [
    ("Timeout", r"\b(?:timeouts?|timed out|time out)\b"),
    ("Memory / hardware error", r"\b(?:parity|ecc|machine check|tlb|memory error|hardware error|out of memory)\b"),
    ("Connectivity issue", r"\b(?:connection refused|connection reset|connection failed|failed to connect|unreachable|socket error|broken pipe)\b"),
    ("Authentication issue", r"\b(?:unauthorized|authentication fail\w*|unable to validate token|failed to fetch token|validating token|permission denied)\b"),
    ("Exception / failure", r"\b(?:exception|traceback|failed|failure|fatal|error)\b"),
    ("Retry / restart", r"\b(?:retr(?:y|ies|ying|ied)|restart\w*|reboot\w*)\b"),
    ("VM lifecycle", r"\b(?:VM (?:started|stopped|paused|resumed)|instance (?:spawned|destroyed)|terminating instance|spawn the instance|build instance)\b"),
    ("Resource accounting", r"\b(?:final resource view|total usable vcpus|total memory:|total disk:|total vcpu:|attempting claim|claim successful)\b"),
    ("Block allocation", r"\ballocateBlock\b"),
    ("Block reception", r"\b(?:receiving|received) block\b"),
    ("Block deletion", r"\b(?:deleting block|NameSystem\.delete)\b"),
    ("Block verification", r"\bverification (?:succeeded|successful)\b"),
    ("Block serving", r"\bserved block\b"),
    ("Block map update", r"\baddStoredBlock\b"),
    ("Packet responder termination", r"\bPacketResponder.*\bterminating\b"),
]
COMPILED_EVENT_RULES = [(name, re.compile(pat, re.I)) for name, pat in HEURISTIC_EVENT_RULES]

MASK_RULES = [
    (re.compile(r"\b(?:req-)?[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b"), "<UUID>"),
    (re.compile(r"\bblk_-?\d+\b"), "<BLOCK>"),
    (re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\d.])"), "<IP>"),
    (re.compile(r"\b[0-9a-fA-F]{16,}\b"), "<HEX>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<HEX>"),
    (re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])"), "<NUM>"),
]


def mask_message_pattern(row: Dict[str, Any]) -> str:
    msg = str(row.get("message") or "")
    if row.get("http_method") and row.get("http_path"):
        raw = f"{row['http_method']} {row['http_path']} status={row.get('status_code') or '?'}"
        path, status = raw.rsplit(" status=", 1)
        for regex_pat, repl in MASK_RULES:
            path = regex_pat.sub(repl, path)
        return f"{path} status={status}"
    for regex_pat, repl in MASK_RULES:
        msg = regex_pat.sub(repl, msg)
    return " ".join(msg.split())[:500]


def classify_heuristic_event(row: Dict[str, Any]) -> str:
    if row.get("http_method") and row.get("status_code"):
        code = str(row["status_code"])
        return f"HTTP {code[0]}xx response" if code.isdigit() and len(code) == 3 else "HTTP response"
    msg = str(row.get("message") or "")
    for name, regex_pat in COMPILED_EVENT_RULES:
        if regex_pat.search(msg):
            return name
    return "Other / unclassified"


def _row_evidence(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        k: row.get(k)
        for k in ("log_id", "source_file", "line_number", "timestamp", "service", "component", "level", "raw_log")
    }


def _finite_nonneg(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        x = float(value)
        return x if math.isfinite(x) and x >= 0 else None
    except (ValueError, TypeError):
        return None


class StreamingMetricStats:
    """Exact count/mean/min/max and deterministic reservoir sample for percentiles."""

    def __init__(self):
        self.n = 0
        self.total = 0.0
        self.lo: Optional[float] = None
        self.hi: Optional[float] = None
        self.sample: List[float] = []
        self.rng = random.Random(42)

    def add(self, x: float) -> None:
        self.n += 1
        self.total += x
        self.lo = x if self.lo is None else min(x, self.lo)
        self.hi = x if self.hi is None else max(x, self.hi)
        if len(self.sample) < 10000:
            self.sample.append(x)
        else:
            idx = self.rng.randrange(self.n)
            if idx < len(self.sample):
                self.sample[idx] = x

    def result(self) -> Dict[str, Any]:
        data = sorted(self.sample)

        def q(p: float) -> float:
            k = (len(data) - 1) * p
            a = int(k)
            b = min(a + 1, len(data) - 1)
            return round(data[a] + (data[b] - data[a]) * (k - a), 4)

        return {
            "count": self.n,
            "mean": round(self.total / self.n, 4),
            "min": self.lo,
            "max": self.hi,
            "p50": q(0.5),
            "p95": q(0.95),
            "p99": q(0.99),
            "percentiles_approximate": self.n > len(data),
        }


class RunExplorationAccumulator:
    """Accumulates exploration stats for a single processing run (single or mixed format)."""

    def __init__(
        self,
        fields: List[str],
        max_patterns: int = 20000,
        dynamic_metric_descriptions: Optional[Dict[str, str]] = None,
    ):
        self.fields = fields
        self.cap = max_patterns
        self.dynamic_metric_descriptions = dynamic_metric_descriptions or {}
        self.n = 0
        self.datasets: Counter = Counter()
        self.levels: Counter = Counter()
        self.raw_levels: Counter = Counter()
        self.services: Dict[str, Counter] = defaultdict(Counter)
        self.components: Dict[Tuple[str, str], Counter] = defaultdict(Counter)
        self.events: Counter = Counter()
        self.examples: Dict[str, Dict[str, Any]] = {}
        self.patterns: Counter = Counter()
        self.pattern_examples: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self.untracked = 0
        self.coverage: Counter = Counter()
        self.attrs_coverage: Counter = Counter()
        self.status: Counter = Counter()
        self.labels: Counter = Counter()
        self.label_codes: Counter = Counter()
        self.stats: Dict[str, StreamingMetricStats] = defaultdict(StreamingMetricStats)
        self.service_stats: Dict[str, Dict[str, StreamingMetricStats]] = defaultdict(
            lambda: defaultdict(StreamingMetricStats)
        )
        self.first: Optional[datetime] = None
        self.last: Optional[datetime] = None
        self.prev: Optional[datetime] = None
        self.quality: Counter = Counter()
        self.sample: Optional[Dict[str, Any]] = None
        self.sources: Counter = Counter()
        self.source_prev: Dict[str, int] = {}
        self.hosts: Counter = Counter()
        self.time_buckets: Dict[str, Counter] = defaultdict(Counter)

    def add(self, r: Dict[str, Any]) -> None:
        self.n += 1
        self.datasets[r.get("dataset") or "unknown"] += 1
        src = r.get("source_file") or "(unknown)"
        self.sources[src] += 1
        if self.sample is None:
            self.sample = _row_evidence(r)

        level = r.get("level") or "UNKNOWN"
        service = r.get("service") or "(unknown)"
        comp = r.get("component") or "(unknown)"
        self.levels[level] += 1
        self.raw_levels[r.get("level_raw") or "(missing)"] += 1
        for c in (self.services[service], self.components[(service, comp)]):
            c["logs"] += 1
            c[level] += 1

        for field in self.fields:
            if r.get(field) not in (None, "", "[]", "{}", "null"):
                self.coverage[field] += 1

        for field in REQUIRED_EXPLORE_COLUMNS:
            if field not in ("service", "message", "component") and not r.get(field):
                self.quality["missing_" + field] += 1

        # Timestamp parsing & hourly/minute bucketing
        ts_str = r.get("timestamp")
        if ts_str:
            try:
                t = datetime.fromisoformat(str(ts_str))
                self.first = t if self.first is None else min(self.first, t)
                self.last = t if self.last is None else max(self.last, t)
                if self.prev is not None and t < self.prev:
                    self.quality["out_of_order_timestamps"] += 1
                self.prev = t
                bucket_key = t.strftime("%Y-%m-%dT%H:%M:00")
                self.time_buckets[bucket_key]["logs"] += 1
                if level in ("ERROR", "CRITICAL"):
                    self.time_buckets[bucket_key]["errors"] += 1
                elif level == "WARNING":
                    self.time_buckets[bucket_key]["warnings"] += 1
            except (ValueError, TypeError):
                self.quality["invalid_or_incompatible_timestamp"] += 1
        else:
            self.quality["missing_timestamp"] += 1

        try:
            line = int(r["line_number"])
            prev = self.source_prev.get(src, 0)
            if line > prev + 1:
                self.quality["source_line_gaps_observed"] += line - prev - 1
            elif line <= prev:
                self.quality["non_increasing_source_line_numbers"] += 1
            self.source_prev[src] = line
        except (TypeError, ValueError):
            self.quality["invalid_line_number"] += 1

        try:
            attrs = json.loads(r.get("attributes") or "{}")
            ids = json.loads(r.get("resource_ids") or "[]")
            if not isinstance(attrs, dict) or not isinstance(ids, list):
                raise ValueError("wrong JSON type")
        except (ValueError, TypeError):
            self.quality["invalid_json_fields"] += 1
            attrs = {}

        for k, v in attrs.items():
            if v not in (None, "", [], {}):
                self.attrs_coverage[k] += 1

        if r.get("host"):
            self.hosts[r["host"]] += 1

        if r.get("ground_truth") in ("0", "1", 0, 1):
            self.labels[str(r["ground_truth"])] += 1
        else:
            self.labels["unlabeled"] += 1
        if r.get("label_code"):
            self.label_codes[r["label_code"]] += 1

        code = str(r.get("status_code") or "")
        if code:
            self.status[code] += 1
            self.services[service]["http_requests"] += 1
            if code.startswith("4"):
                self.services[service]["http_4xx"] += 1
            if code.startswith("5"):
                self.services[service]["http_5xx"] += 1

        cat = classify_heuristic_event(r)
        self.events[cat] += 1
        self.examples.setdefault(cat, _row_evidence(r))
        self.services[service]["event:" + cat] += 1
        if level in ("ERROR", "CRITICAL", "WARNING"):
            self.examples.setdefault("Severity " + level, _row_evidence(r))

        p = (service, comp, mask_message_pattern(r))
        if p in self.patterns or len(self.patterns) < self.cap:
            self.patterns[p] += 1
            self.pattern_examples.setdefault(p, _row_evidence(r))
        else:
            self.untracked += 1

        # Canonical numerical metrics
        for k in ("latency_ms", "operation_duration_ms", "response_bytes"):
            val = r.get(k)
            if val not in (None, ""):
                num = _finite_nonneg(val)
                if num is None:
                    self.quality["invalid_metric_" + k] += 1
                else:
                    self.stats[k].add(num)
                    self.service_stats[service][k].add(num)

        # Dynamic / attribute numerical metrics (only valid finite non-negative observations)
        for ak, av in attrs.items():
            if ak in ("utc_offset_seconds",) or isinstance(av, (dict, list, bool)) or av in (None, ""):
                continue
            if ak in CORE_METRIC_DESCRIPTIONS or ak in self.dynamic_metric_descriptions or isinstance(av, (int, float)):
                num = _finite_nonneg(av)
                if num is not None:
                    self.stats[ak].add(num)
                    self.service_stats[service][ak].add(num)

    def result(self, top: int = 20) -> Dict[str, Any]:
        def summarize(c: Counter) -> Dict[str, Any]:
            n = c["logs"]
            req = c["http_requests"]
            return {
                "logs": n,
                "severity_counts": {
                    k: v
                    for k, v in c.items()
                    if k not in ("logs", "http_requests", "http_4xx", "http_5xx")
                    and not k.startswith("event:")
                },
                "error_or_critical_log_pct": round(100 * (c["ERROR"] + c["CRITICAL"]) / n, 4) if n else 0.0,
                "warning_log_pct": round(100 * c["WARNING"] / n, 4) if n else 0.0,
                "http_requests": req,
                "http_4xx_pct": round(100 * c["http_4xx"] / req, 4) if req else None,
                "http_5xx_pct": round(100 * c["http_5xx"] / req, 4) if req else None,
                "event_counts": {k[6:]: v for k, v in c.items() if k.startswith("event:")},
            }

        dynamic_field_cov = {
            k: {
                "present": v,
                "missing_or_empty": self.n - v,
                "coverage_pct": round(100 * v / self.n, 3) if self.n else 0.0,
            }
            for k, v in sorted(self.attrs_coverage.items())
        }

        all_metric_descs = {**CORE_METRIC_DESCRIPTIONS, **self.dynamic_metric_descriptions}
        metrics_out: Dict[str, Any] = {}
        for k, stat in self.stats.items():
            is_dynamic = k not in ("latency_ms", "operation_duration_ms", "response_bytes")
            desc = all_metric_descs.get(k, k.replace("_", " ").title())
            metrics_out[k] = {
                "description": desc,
                "is_dynamic": is_dynamic,
                **stat.result(),
            }

        timeline = [
            {
                "window_start": ts,
                "logs": counts["logs"],
                "errors": counts["errors"],
                "warnings": counts["warnings"],
            }
            for ts, counts in sorted(self.time_buckets.items())
        ]

        return {
            "total_logs": self.n,
            "datasets": dict(self.datasets),
            "source_files": dict(self.sources),
            "first_timestamp": self.first.isoformat() if self.first else None,
            "last_timestamp": self.last.isoformat() if self.last else None,
            "duration_seconds": round((self.last - self.first).total_seconds(), 3)
            if self.first and self.last
            else None,
            "columns": self.fields,
            "field_coverage": {
                k: {
                    "present": self.coverage[k],
                    "missing_or_empty": self.n - self.coverage[k],
                    "coverage_pct": round(100 * self.coverage[k] / self.n, 3) if self.n else 0.0,
                }
                for k in self.fields
            },
            "attribute_coverage": dict(self.attrs_coverage),
            "dynamic_field_coverage": dynamic_field_cov,
            "severity_counts": dict(self.levels),
            "original_severity_counts": dict(self.raw_levels),
            "overall_error_or_critical_log_pct": round(
                100 * (self.levels["ERROR"] + self.levels["CRITICAL"]) / self.n, 4
            )
            if self.n
            else 0.0,
            "overall_warning_log_pct": round(100 * self.levels["WARNING"] / self.n, 4)
            if self.n
            else 0.0,
            "services": {
                k: {
                    **summarize(c),
                    "metrics": {m: self.service_stats[k][m].result() for m in self.service_stats[k]},
                }
                for k, c in sorted(self.services.items(), key=lambda x: -x[1]["logs"])
            },
            "components": [
                {"service": s, "component": comp, **summarize(v)}
                for (s, comp), v in sorted(self.components.items(), key=lambda x: -x[1]["logs"])
            ],
            "event_counts": dict(self.events.most_common()),
            "event_classification_mode": "heuristic_regex_rules",
            "event_evidence": self.examples,
            "top_patterns": [
                {
                    "service": s,
                    "component": comp,
                    "pattern": pat,
                    "count": cnt,
                    "evidence": self.pattern_examples[(s, comp, pat)],
                }
                for (s, comp, pat), cnt in self.patterns.most_common(top)
            ],
            "tracked_distinct_patterns": len(self.patterns),
            "untracked_pattern_rows": self.untracked,
            "timeline": timeline,
            "http_status_counts": dict(self.status),
            "metrics": metrics_out,
            "top_hosts": dict(self.hosts.most_common(top)),
            "distinct_known_hosts": len(self.hosts),
            "ground_truth_counts": dict(self.labels),
            "label_code_counts": dict(self.label_codes),
            "quality": dict(self.quality),
            "sample_raw_log": self.sample,
        }


def render_exploration_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# LogPulse — Dataset Exploration Report",
        "",
        f"Source CSV: `{report['input_csv']}`",
        "",
        "Event categories are explicitly heuristic, mutually exclusive, and first-match; masked patterns are regex previews, not Drain3 clusters. "
        "Metrics reflect valid available observations only; reported allocated/accounted capacity (RAM, disk, vCPUs) is not actual host utilization.",
        "",
    ]

    def add(*args: str) -> None:
        lines.extend(args)

    def table(headers: List[str], rows: Any) -> None:
        def safe(v: Any) -> str:
            return str(v if v is not None else "N/A").replace("|", "\\|").replace("\n", " ")

        add("| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |")
        for r in rows:
            add("| " + " | ".join(safe(v) for v in r) + " |")
        add("")

    for g in report["groups"]:
        add(
            f"## {g['dataset']} / {g['run_id']}",
            "",
            f"**Parsed logs:** {g['total_logs']}  ",
            f"**Parsing coverage:** {g.get('parsing_coverage_pct', 'N/A')}%  ",
            f"**Time range:** {g['first_timestamp']} to {g['last_timestamp']}  ",
            f"**Duration (seconds):** {g['duration_seconds']}  ",
            f"**Format description:** `{g['raw_format']}`",
            "",
        )
        if g.get("sample_raw_log"):
            add("**Representative raw log:**", "", "```text", str(g["sample_raw_log"]["raw_log"]), "```", "")
        add("### Canonical field coverage", "")
        table(
            ["Field", "Present", "Missing/empty", "Coverage %"],
            ((k, v["present"], v["missing_or_empty"], v["coverage_pct"]) for k, v in g["field_coverage"].items()),
        )
        if g.get("dynamic_field_coverage"):
            add("### Dynamic attribute coverage", "")
            table(
                ["Attribute", "Present", "Missing/empty", "Coverage %"],
                (
                    (k, v["present"], v["missing_or_empty"], v["coverage_pct"])
                    for k, v in g["dynamic_field_coverage"].items()
                ),
            )
        add(
            "### Services and severity",
            "",
            f"Overall ERROR/CRITICAL log rate: {g['overall_error_or_critical_log_pct']}%; warning log rate: {g['overall_warning_log_pct']}%.",
            "",
        )
        table(
            ["Service", "Logs", "Error/critical %", "Warning %", "HTTP requests", "HTTP 4xx %", "HTTP 5xx %"],
            (
                (
                    k,
                    v["logs"],
                    v["error_or_critical_log_pct"],
                    v["warning_log_pct"],
                    v["http_requests"],
                    v["http_4xx_pct"],
                    v["http_5xx_pct"],
                )
                for k, v in g["services"].items()
            ),
        )
        table(
            ["Component", "Service", "Logs", "Error/critical %", "Warning %"],
            (
                (v["component"], v["service"], v["logs"], v["error_or_critical_log_pct"], v["warning_log_pct"])
                for v in g["components"]
            ),
        )
        table(["Severity", "Count"], g["severity_counts"].items())
        add("### Key heuristic event categories", "")
        table(
            ["Event category", "Count", "Example line"],
            ((k, v, g["event_evidence"][k]["line_number"]) for k, v in g["event_counts"].items()),
        )
        add("### Frequent masked patterns", "")
        table(
            ["Component", "Masked pattern", "Count", "Example line"],
            (
                (p["component"], p["pattern"].replace("<", "&lt;"), p["count"], p["evidence"]["line_number"])
                for p in g["top_patterns"]
            ),
        )
        add("### Available numerical metrics", "")
        if g["metrics"]:
            table(
                ["Metric", "Dynamic", "Count", "Mean", "Min", "Max", "P50", "P95", "P99"],
                (
                    (
                        v["description"],
                        "Yes" if v.get("is_dynamic") else "No",
                        v["count"],
                        v["mean"],
                        v["min"],
                        v["max"],
                        v["p50"],
                        v["p95"],
                        v["p99"],
                    )
                    for v in g["metrics"].values()
                ),
            )
        else:
            add("No numerical performance metrics were extracted for this run.", "")
        if g["http_status_counts"]:
            table(["HTTP status", "Count"], g["http_status_counts"].items())
        add(
            "### Labels and data quality",
            "",
            f"Labels: `{json.dumps(g['ground_truth_counts'])}`",
            "",
            f"Observed quality issues: `{json.dumps(g['quality'])}`",
            "",
        )
    return "\n".join(lines) + "\n"


class ExplorationService:
    """Generates JSON and Markdown exploration reports for processed extraction CSVs."""

    @staticmethod
    def generate_report(
        csv_path: Path,
        output_json_path: Path,
        output_md_path: Path,
        profile: Optional[Dict[str, Any]] = None,
        format_description: str = "Discovered format",
        dynamic_metric_descriptions: Optional[Dict[str, str]] = None,
        top: int = 20,
        max_patterns: int = 20000,
    ) -> Dict[str, Any]:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            fields = list(reader.fieldnames or [])
            missing = REQUIRED_EXPLORE_COLUMNS - set(fields)
            if missing:
                raise ValueError(f"{csv_path}: missing required columns {sorted(missing)}")

            acc = RunExplorationAccumulator(
                fields=fields,
                max_patterns=max_patterns,
                dynamic_metric_descriptions=dynamic_metric_descriptions,
            )
            dataset_name = None
            run_id = None
            for row in reader:
                if dataset_name is None:
                    dataset_name = row.get("dataset") or "unknown"
                if run_id is None:
                    run_id = row.get("run_id") or csv_path.stem
                acc.add(row)

        if acc.n == 0:
            group_data: Dict[str, Any] = {
                "dataset": profile.get("dataset", "unknown") if profile else "unknown",
                "run_id": profile.get("run_id", csv_path.stem) if profile else csv_path.stem,
                "raw_format": format_description,
                "total_logs": 0,
                "parsing_coverage_pct": 0.0,
                "first_timestamp": None,
                "last_timestamp": None,
                "duration_seconds": None,
                "columns": fields,
                "field_coverage": {},
                "dynamic_field_coverage": {},
                "severity_counts": {},
                "original_severity_counts": {},
                "overall_error_or_critical_log_pct": 0.0,
                "overall_warning_log_pct": 0.0,
                "services": {},
                "components": [],
                "event_counts": {},
                "event_classification_mode": "heuristic_regex_rules",
                "event_evidence": {},
                "top_patterns": [],
                "tracked_distinct_patterns": 0,
                "untracked_pattern_rows": 0,
                "timeline": [],
                "http_status_counts": {},
                "metrics": {},
                "top_hosts": {},
                "distinct_known_hosts": 0,
                "ground_truth_counts": {},
                "label_code_counts": {},
                "quality": {},
                "sample_raw_log": None,
            }
        else:
            res = acc.result(top=top)
            parse_rate = profile.get("parse_rate") if profile else 1.0
            group_data = {
                "dataset": ", ".join(sorted(acc.datasets.keys())) if len(acc.datasets) > 1 else (dataset_name or "unknown"),
                "run_id": run_id or csv_path.stem,
                "raw_format": format_description,
                "total_raw_records": profile.get("input_lines", acc.n) if profile else acc.n,
                "rejected_records": profile.get("rejected", 0) if profile else 0,
                "parsing_coverage_pct": round(float(parse_rate) * 100.0, 3) if parse_rate is not None else 0.0,
                **res,
            }

        report: Dict[str, Any] = {
            "input_csv": str(csv_path),
            "groups": [group_data],
        }
        if profile is not None:
            report["original_parser_profile"] = profile

        output_json_path.parent.mkdir(parents=True, exist_ok=True)
        output_md_path.parent.mkdir(parents=True, exist_ok=True)
        output_json_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        output_md_path.write_text(render_exploration_markdown(report), encoding="utf-8")
        return report
