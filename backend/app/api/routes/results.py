"""Schema registry, exploration reports, structured log query, metrics, services, patterns, and overview endpoints."""
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.models.log_format import LogFormat
from app.models.parser_version import ParserVersion
from app.models.processing_job import ProcessingJob
from app.models.schema_field import SchemaField
from app.models.uploaded_file import UploadedFile
from app.schemas.api import OverviewStatsResponse, SchemaFieldResponse
from app.services.exploration.service import classify_heuristic_event, mask_message_pattern
from app.services.schema_registry.service import SchemaRegistryService
from app.api.routes.jobs import serialize_job

router = APIRouter(tags=["schema_and_results"])


def _load_job_with_csv(db: Session, job_id: str) -> ProcessingJob:
    job = db.scalar(
        select(ProcessingJob)
        .options(
            selectinload(ProcessingJob.uploaded_file),
            selectinload(ProcessingJob.parser_version).selectinload(ParserVersion.log_format),
        )
        .where(ProcessingJob.id == job_id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
    return job


def _load_exploration_json(job: ProcessingJob) -> Dict[str, Any]:
    if not job.exploration_report_path or not Path(job.exploration_report_path).exists():
        raise HTTPException(
            status_code=404,
            detail=f"Exploration report for job '{job.id}' is not ready yet",
        )
    return json.loads(Path(job.exploration_report_path).read_text(encoding="utf-8"))


def _iter_filtered_csv(
    csv_path: Path,
    service: Optional[str] = None,
    component: Optional[str] = None,
    level: Optional[str] = None,
    event_category: Optional[str] = None,
    status_code: Optional[str] = None,
    search: Optional[str] = None,
    from_time: Optional[str] = None,
    to_time: Optional[str] = None,
) -> List[Dict[str, Any]]:
    q = search.lower().strip() if search else None
    rows: List[Dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if service and (row.get("service") or "(unknown)") != service:
                continue
            if component and (row.get("component") or "(unknown)") != component:
                continue
            if level and (row.get("level") or "UNKNOWN") != level:
                continue
            if status_code and str(row.get("status_code") or "") != status_code:
                continue
            if from_time and (not row.get("timestamp") or row["timestamp"] < from_time):
                continue
            if to_time and (not row.get("timestamp") or row["timestamp"] > to_time):
                continue
            evt = classify_heuristic_event(row)
            if event_category and evt != event_category:
                continue
            if q:
                haystack = " ".join(
                    str(row.get(k) or "")
                    for k in (
                        "raw_log",
                        "message",
                        "log_id",
                        "request_id",
                        "resource_ids",
                        "execution_id",
                        "host",
                        "service",
                        "component",
                        "attributes",
                    )
                ).lower()
                if q not in haystack:
                    continue
            row["_event"] = evt
            rows.append(row)
    return rows


@router.get("/api/v1/schema/fields", response_model=List[SchemaFieldResponse])
def list_schema_fields(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    svc = SchemaRegistryService(db)
    return svc.list_fields(dynamic_only=False)


@router.get("/api/v1/schema/dynamic-fields", response_model=List[SchemaFieldResponse])
def list_dynamic_fields(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    svc = SchemaRegistryService(db)
    return svc.list_fields(dynamic_only=True)


@router.get("/api/v1/results/{job_id}/exploration")
def get_exploration(
    job_id: str,
    format: str = Query(default="json", pattern="^(json|md)$"),
    db: Session = Depends(get_db),
):
    job = _load_job_with_csv(db, job_id)
    if format == "md":
        if not job.exploration_md_path or not Path(job.exploration_md_path).exists():
            raise HTTPException(status_code=404, detail="Markdown exploration report not available")
        return PlainTextResponse(
            content=Path(job.exploration_md_path).read_text(encoding="utf-8"),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{job.id[:8]}.exploration.md"'},
        )
    return _load_exploration_json(job)


@router.get("/api/v1/results/{job_id}/logs")
def get_result_logs(
    job_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    service: Optional[str] = None,
    component: Optional[str] = None,
    level: Optional[str] = None,
    event_category: Optional[str] = None,
    status_code: Optional[str] = None,
    search: Optional[str] = None,
    from_time: Optional[str] = None,
    to_time: Optional[str] = None,
    sort_desc: bool = False,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    job = _load_job_with_csv(db, job_id)
    if not job.output_csv_path or not Path(job.output_csv_path).exists():
        return {"items": [], "total": 0, "page": page, "page_size": page_size}

    rows = _iter_filtered_csv(
        Path(job.output_csv_path),
        service=service,
        component=component,
        level=level,
        event_category=event_category,
        status_code=status_code,
        search=search,
        from_time=from_time,
        to_time=to_time,
    )
    if sort_desc:
        rows.reverse()

    total = len(rows)
    start = (page - 1) * page_size
    page_rows = rows[start : start + page_size]

    items: List[Dict[str, Any]] = []
    for r in page_rows:
        try:
            attrs_obj = json.loads(r.get("attributes") or "{}")
        except ValueError:
            attrs_obj = {}
        try:
            res_ids = json.loads(r.get("resource_ids") or "[]")
        except ValueError:
            res_ids = []
        items.append(
            {
                **r,
                "attributes_parsed": attrs_obj,
                "resource_ids_parsed": res_ids,
            }
        )

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/api/v1/results/{job_id}/metrics")
def get_result_metrics(
    job_id: str,
    service: Optional[str] = None,
    component: Optional[str] = None,
    level: Optional[str] = None,
    from_time: Optional[str] = None,
    to_time: Optional[str] = None,
    metric_name: str = Query(default="latency_ms"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    job = _load_job_with_csv(db, job_id)
    report = _load_exploration_json(job)
    group = report["groups"][0] if report.get("groups") else {}

    # If no active drilldown filter, return precomputed streaming metrics + compute histogram for selected metric
    has_filters = any([service, component, level, from_time, to_time])
    histogram: List[Dict[str, Any]] = []

    if job.output_csv_path and Path(job.output_csv_path).exists():
        csv_path = Path(job.output_csv_path)
        if has_filters:
            from app.services.exploration.service import RunExplorationAccumulator

            with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                fields = list(reader.fieldnames or [])
            acc = RunExplorationAccumulator(fields=fields)
            filtered = _iter_filtered_csv(
                csv_path,
                service=service,
                component=component,
                level=level,
                from_time=from_time,
                to_time=to_time,
            )
            for r in filtered:
                acc.add(r)
            group = acc.result() if acc.n else {**group, "total_logs": 0, "timeline": [], "metrics": {}, "http_status_counts": {}, "severity_counts": {}}

        # Compute 15-bin histogram for requested numerical metric (canonical or dynamic attribute)
        vals: List[float] = []
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for r in reader:
                if service and (r.get("service") or "(unknown)") != service:
                    continue
                if component and (r.get("component") or "(unknown)") != component:
                    continue
                if level and (r.get("level") or "UNKNOWN") != level:
                    continue
                if from_time and (not r.get("timestamp") or r["timestamp"] < from_time):
                    continue
                if to_time and (not r.get("timestamp") or r["timestamp"] > to_time):
                    continue
                v = r.get(metric_name)
                if v in (None, ""):
                    try:
                        attrs = json.loads(r.get("attributes") or "{}")
                        v = attrs.get(metric_name)
                    except ValueError:
                        v = None
                if v not in (None, "") and not isinstance(v, bool):
                    try:
                        fv = float(v)
                        if fv >= 0:
                            vals.append(fv)
                    except (ValueError, TypeError):
                        pass

        if vals:
            lo, hi = min(vals), max(vals)
            bins = 12
            if lo == hi:
                histogram = [{"bucket": f"{lo:.2f}", "count": len(vals)}]
            else:
                step = (hi - lo) / bins
                counts = [0] * bins
                for fv in vals:
                    idx = min(bins - 1, int((fv - lo) / step))
                    counts[idx] += 1
                histogram = [
                    {
                        "bucket": f"{lo + i * step:.1f}–{lo + (i + 1) * step:.1f}",
                        "count": counts[i],
                    }
                    for i in range(bins)
                ]

    return {
        "job_id": job_id,
        "summary": group,
        "selected_metric": metric_name,
        "histogram": histogram,
    }


@router.get("/api/v1/results/{job_id}/services")
def get_result_services(job_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    job = _load_job_with_csv(db, job_id)
    report = _load_exploration_json(job)
    group = report["groups"][0] if report.get("groups") else {}
    return {
        "job_id": job_id,
        "services": group.get("services", {}),
        "components": group.get("components", []),
        "top_hosts": group.get("top_hosts", {}),
        "distinct_known_hosts": group.get("distinct_known_hosts", 0),
    }


@router.get("/api/v1/results/{job_id}/patterns")
def get_result_patterns(job_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    job = _load_job_with_csv(db, job_id)
    report = _load_exploration_json(job)
    group = report["groups"][0] if report.get("groups") else {}
    return {
        "job_id": job_id,
        "event_classification_mode": group.get("event_classification_mode", "heuristic_regex_rules"),
        "event_counts": group.get("event_counts", {}),
        "event_evidence": group.get("event_evidence", {}),
        "top_patterns": group.get("top_patterns", []),
        "tracked_distinct_patterns": group.get("tracked_distinct_patterns", 0),
        "untracked_pattern_rows": group.get("untracked_pattern_rows", 0),
    }


@router.get("/api/v1/overview", response_model=OverviewStatsResponse)
def get_overview(db: Session = Depends(get_db)) -> OverviewStatsResponse:
    total_files = db.scalar(select(func.count(UploadedFile.id))) or 0
    total_logs = db.scalar(select(func.coalesce(func.sum(ProcessingJob.parsed_records), 0))) or 0
    active_parsers = (
        db.scalar(select(func.count(ParserVersion.id)).where(ParserVersion.status == "active")) or 0
    )
    llm_parsers = (
        db.scalar(
            select(func.count(ParserVersion.id)).where(
                ParserVersion.generation_source == "llm",
                ParserVersion.status == "active",
            )
        )
        or 0
    )
    recognized_formats = (
        db.scalar(select(func.count(LogFormat.id)).where(LogFormat.active.is_(True))) or 0
    )
    total_dynamic_fields = (
        db.scalar(select(func.count(SchemaField.id)).where(SchemaField.is_canonical.is_(False)))
        or 0
    )

    avg_cov_raw = db.scalar(
        select(func.avg(ProcessingJob.parsing_success_rate)).where(
            ProcessingJob.parsing_success_rate.is_not(None),
            ProcessingJob.status.in_(["completed", "completed_with_warnings"]),
        )
    )
    avg_cov = round(float(avg_cov_raw) * 100.0, 2) if avg_cov_raw is not None else 0.0

    recent_jobs = db.scalars(
        select(ProcessingJob)
        .options(
            selectinload(ProcessingJob.uploaded_file),
            selectinload(ProcessingJob.parser_version).selectinload(ParserVersion.log_format),
        )
        .order_by(ProcessingJob.created_at.desc())
        .limit(8)
    ).all()

    reuse_rows = db.scalars(
        select(ParserVersion)
        .options(selectinload(ParserVersion.log_format))
        .where(ParserVersion.status == "active")
        .order_by(ParserVersion.reuse_count.desc())
        .limit(12)
    ).all()

    reuse_stats = [
        {
            "parser_version_id": pv.id,
            "format_name": pv.log_format.name if pv.log_format else "unknown",
            "version": pv.version,
            "generation_source": pv.generation_source,
            "reuse_count": pv.reuse_count,
            "validation_score": pv.validation_score,
        }
        for pv in reuse_rows
    ]

    return OverviewStatsResponse(
        total_uploaded_files=total_files,
        total_processed_logs=int(total_logs),
        active_parser_configurations=active_parsers,
        llm_generated_parsers=llm_parsers,
        recognized_log_formats=recognized_formats,
        average_parsing_coverage=avg_cov,
        total_dynamic_fields=total_dynamic_fields,
        recent_jobs=[serialize_job(j) for j in recent_jobs],
        parser_reuse_stats=reuse_stats,
    )
