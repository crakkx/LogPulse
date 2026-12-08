"""Adaptive metric & feature selection grounded in canonical and dynamic schema definitions."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import duckdb
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.contracts.schemas import FeatureSelectionPlan, SelectedFeatureSpec
from app.core.constants import CORE_METRIC_DESCRIPTIONS
from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider
from app.models.schema_field import SchemaField

NON_METRIC_NUMERIC_FIELDS = {
    "line_number",
    "epoch_seconds",
    "ground_truth",
    "status_code",  # Categorical HTTP status; converted into http_4xx_rate / http_5xx_rate instead
}
ALLOCATION_ACCOUNTING_FIELDS = {
    "physical_ram_mb",
    "used_ram_mb",
    "physical_disk_gb",
    "used_disk_gb",
    "total_vcpus",
    "used_vcpus",
}


def profile_available_metrics(
    csv_path: Path,
    db: Session,
) -> Dict[str, Any]:
    """Use DuckDB over parsed CSV to profile numerical coverage, timestamp span, and dynamic attribute metrics."""
    con = duckdb.connect(database=":memory:")
    csv_str = str(csv_path).replace("'", "''")
    rel = con.execute(f"SELECT * FROM read_csv_auto('{csv_str}', all_varchar=true)")
    cols = [d[0] for d in rel.description]

    row_count = con.execute(f"SELECT COUNT(*) FROM read_csv_auto('{csv_str}', all_varchar=true)").fetchone()[0]
    if row_count == 0:
        return {
            "total_records": 0,
            "services": [],
            "timestamp_coverage_pct": 0.0,
            "duration_seconds": 0.0,
            "canonical_metrics": {},
            "dynamic_metrics": {},
            "excluded_fields": {},
        }

    services_rows = con.execute(
        f"SELECT COALESCE(NULLIF(service, ''), '(unknown)') AS svc, COUNT(*) AS cnt "
        f"FROM read_csv_auto('{csv_str}', all_varchar=true) GROUP BY 1 ORDER BY 2 DESC"
    ).fetchall()
    services = [{"service": r[0], "count": int(r[1])} for r in services_rows]

    ts_stats = con.execute(
        f"SELECT COUNT(NULLIF(timestamp, '')), MIN(NULLIF(timestamp, '')), MAX(NULLIF(timestamp, '')) "
        f"FROM read_csv_auto('{csv_str}', all_varchar=true)"
    ).fetchone()
    ts_valid = int(ts_stats[0] or 0)
    first_ts, last_ts = ts_stats[1], ts_stats[2]
    duration_sec = 0.0
    if first_ts and last_ts:
        try:
            from datetime import datetime

            duration_sec = max(
                0.0,
                (datetime.fromisoformat(str(last_ts)) - datetime.fromisoformat(str(first_ts))).total_seconds(),
            )
        except Exception:
            duration_sec = 0.0

    # Check canonical metric coverage
    canonical_metrics: Dict[str, Dict[str, Any]] = {}
    for col in ("latency_ms", "response_bytes", "operation_duration_ms", "status_code"):
        if col not in cols:
            continue
        cnt = con.execute(
            f"SELECT COUNT(*) FROM read_csv_auto('{csv_str}', all_varchar=true) WHERE NULLIF({col}, '') IS NOT NULL"
        ).fetchone()[0]
        if cnt > 0:
            canonical_metrics[col] = {
                "count": int(cnt),
                "coverage_pct": round(100.0 * cnt / row_count, 2),
                "description": CORE_METRIC_DESCRIPTIONS.get(col, col),
            }

    # Scan sample of attributes JSON for dynamic numerical keys + check schema registry
    dyn_fields_db = {
        sf.field_name: sf
        for sf in db.scalars(select(SchemaField).where(SchemaField.is_canonical.is_(False))).all()
    }
    attr_rows = con.execute(
        f"SELECT attributes FROM read_csv_auto('{csv_str}', all_varchar=true) WHERE attributes IS NOT NULL AND attributes != '{{}}' LIMIT 5000"
    ).fetchall()
    dyn_counts: Dict[str, int] = {}
    for (raw_attr,) in attr_rows:
        try:
            obj = json.loads(raw_attr)
            if not isinstance(obj, dict):
                continue
            for k, v in obj.items():
                if isinstance(v, bool) or v is None:
                    continue
                try:
                    float(v)
                    dyn_counts[k] = dyn_counts.get(k, 0) + 1
                except (ValueError, TypeError):
                    pass
        except (ValueError, TypeError):
            continue

    dynamic_metrics: Dict[str, Dict[str, Any]] = {}
    excluded_fields: Dict[str, str] = {
        "line_number": "Source line provenance identifier, not a performance measurement",
        "epoch_seconds": "Temporal index, not a performance measurement",
        "ground_truth": "Evaluation-only label; strictly excluded from detector features",
        "status_code": "Categorical HTTP status; transformed into http_4xx_rate and http_5xx_rate",
    }

    scanned_n = max(1, len(attr_rows))
    for k, cnt in sorted(dyn_counts.items()):
        if k == "utc_offset_seconds":
            excluded_fields[k] = "Timezone offset metadata"
            continue
        sf = dyn_fields_db.get(k)
        is_alloc = k in ALLOCATION_ACCOUNTING_FIELDS
        dynamic_metrics[k] = {
            "sample_count": cnt,
            "estimated_coverage_pct": round(100.0 * cnt / row_count, 2) if len(attr_rows) < 5000 else round(100.0 * cnt / scanned_n, 2),
            "unit": sf.unit if sf else None,
            "description": sf.description if sf else CORE_METRIC_DESCRIPTIONS.get(k, k),
            "is_allocation_accounting": is_alloc,
        }
        if is_alloc:
            excluded_fields[k] = "Reported allocated/accounted capacity snapshot, not measured live utilization"

    con.close()
    return {
        "total_records": int(row_count),
        "services": services,
        "timestamp_coverage_pct": round(100.0 * ts_valid / row_count, 2),
        "first_timestamp": first_ts,
        "last_timestamp": last_ts,
        "duration_seconds": round(duration_sec, 2),
        "canonical_metrics": canonical_metrics,
        "dynamic_metrics": dynamic_metrics,
        "excluded_fields": excluded_fields,
    }


def build_feature_selection_plan(
    profile: Dict[str, Any],
    window_candidates: Optional[List[int]] = None,
    provider: Optional[BaseLLMProvider] = None,
    use_llm: bool = True,
) -> Tuple[FeatureSelectionPlan, int]:
    """Select analytical features & windows based on schema availability (LLM-assisted with deterministic validation)."""
    duration = float(profile.get("duration_seconds") or 0.0)
    if window_candidates:
        windows = [int(w) for w in window_candidates if int(w) > 0]
    elif duration > 86400:
        windows = [300, 900]
    elif duration > 300:
        windows = [30, 60]
    else:
        windows = [10, 30]

    # Build deterministic valid catalog of available features
    valid_specs: List[SelectedFeatureSpec] = [
        SelectedFeatureSpec(
            feature_name="log_count",
            source_field="log_id",
            aggregation="count",
            unit="records",
            rationale="Tracks overall service traffic volume per window",
        ),
        SelectedFeatureSpec(
            feature_name="error_rate",
            source_field="level",
            aggregation="rate",
            unit="ratio",
            rationale="Fraction of ERROR and CRITICAL records per window",
        ),
        SelectedFeatureSpec(
            feature_name="warning_rate",
            source_field="level",
            aggregation="rate",
            unit="ratio",
            rationale="Fraction of WARNING records per window",
        ),
        SelectedFeatureSpec(
            feature_name="critical_count",
            source_field="level",
            aggregation="count",
            unit="records",
            rationale="Tracks high-severity CRITICAL/FATAL log occurrences",
        ),
    ]

    canon = profile.get("canonical_metrics") or {}
    if "status_code" in canon:
        valid_specs.extend(
            [
                SelectedFeatureSpec(
                    feature_name="http_request_count",
                    source_field="status_code",
                    aggregation="count",
                    unit="requests",
                    rationale="HTTP request denominator required for valid 4xx/5xx rates",
                ),
                SelectedFeatureSpec(
                    feature_name="http_4xx_rate",
                    source_field="status_code",
                    aggregation="rate",
                    unit="ratio",
                    rationale="Client error rate over windows with non-zero HTTP requests",
                ),
                SelectedFeatureSpec(
                    feature_name="http_5xx_rate",
                    source_field="status_code",
                    aggregation="rate",
                    unit="ratio",
                    rationale="Server error rate over windows with non-zero HTTP requests",
                ),
            ]
        )
    if "latency_ms" in canon:
        valid_specs.extend(
            [
                SelectedFeatureSpec(
                    feature_name="latency_mean_ms",
                    source_field="latency_ms",
                    aggregation="mean",
                    unit="ms",
                    rationale="Mean HTTP response latency",
                ),
                SelectedFeatureSpec(
                    feature_name="latency_p95_ms",
                    source_field="latency_ms",
                    aggregation="p95",
                    unit="ms",
                    rationale="Tail HTTP latency (95th percentile)",
                ),
            ]
        )
    if "operation_duration_ms" in canon:
        valid_specs.append(
            SelectedFeatureSpec(
                feature_name="operation_duration_p95_ms",
                source_field="operation_duration_ms",
                aggregation="p95",
                unit="ms",
                rationale="Tail duration of internal operations",
            )
        )

    for dyn_name, dyn_info in (profile.get("dynamic_metrics") or {}).items():
        if dyn_info.get("is_allocation_accounting"):
            # Include only as capacity accounting context, not CPU utilization
            continue
        valid_specs.extend(
            [
                SelectedFeatureSpec(
                    feature_name=f"{dyn_name}_mean",
                    source_field=dyn_name,
                    aggregation="mean",
                    unit=dyn_info.get("unit"),
                    rationale=f"Mean of discovered metric '{dyn_name}'",
                ),
                SelectedFeatureSpec(
                    feature_name=f"{dyn_name}_max",
                    source_field=dyn_name,
                    aggregation="max",
                    unit=dyn_info.get("unit"),
                    rationale=f"Peak observed '{dyn_name}' per window",
                ),
            ]
        )

    llm_calls = 0
    reasoning = "Deterministic schema-guided feature plan selecting all valid count, rate, and continuous measurements."
    if use_llm:
        try:
            prov = provider or get_llm_provider()
            prompt_data = {
                "available_valid_features": [s.model_dump() for s in valid_specs],
                "excluded_fields": profile.get("excluded_fields", {}),
                "window_candidates_seconds": windows,
                "total_records": profile.get("total_records", 0),
                "duration_seconds": duration,
            }
            comp = prov.generate_json(
                [
                    {
                        "role": "system",
                        "content": (
                            "You are the LogPulse Metric Intelligence planner. Given `available_valid_features`, "
                            "choose the subset of features and window sizes to engineer, plus a concise `reasoning_summary`. "
                            "Never select excluded fields. Return JSON: {\"selected_feature_names\": [...], \"window_seconds\": [...], \"reasoning_summary\": \"...\"}"
                        ),
                    },
                    {"role": "user", "content": json.dumps(prompt_data, indent=2)},
                ]
            )
            llm_calls += 1
            chosen_names = set(comp.parsed_json.get("selected_feature_names") or [])
            valid_by_name = {s.feature_name: s for s in valid_specs}
            filtered = [valid_by_name[n] for n in chosen_names if n in valid_by_name]
            if filtered:
                valid_specs = filtered
            if isinstance(comp.parsed_json.get("reasoning_summary"), str):
                reasoning = comp.parsed_json["reasoning_summary"][:400]
        except (LLMProviderError, Exception):
            pass

    plan = FeatureSelectionPlan(
        selected_features=valid_specs,
        window_seconds=windows,
        detectors_to_run=["statistical", "isolation_forest", "trends"],
        excluded_fields=profile.get("excluded_fields", {}),
        reasoning_summary=reasoning,
    )
    return plan, llm_calls
