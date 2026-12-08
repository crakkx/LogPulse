"""Processing job status, SSE events, results summary, CSV downloads, and rejections."""
import asyncio
import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db, get_session_factory
from app.models.parser_version import ParserVersion
from app.models.processing_job import ProcessingJob, ProcessingJobParser
from app.models.schema_field import ParserField
from app.schemas.api import JobParserSummary, PaginatedJobsResponse, ProcessingJobResponse
from app.services.extraction.csv_export import collect_dynamic_attribute_keys, stream_extended_csv

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])

TERMINAL_STATUSES = {"completed", "completed_with_warnings", "failed"}


def serialize_job(job: ProcessingJob) -> ProcessingJobResponse:
    uf = job.uploaded_file
    pv = job.parser_version
    duration_sec: Optional[float] = None
    if job.started_at and job.completed_at:
        duration_sec = round((job.completed_at - job.started_at).total_seconds(), 3)

    parsers_used: List[JobParserSummary] = []
    for link in job.parser_links:
        lpv = link.parser_version
        if lpv and lpv.log_format:
            parsers_used.append(
                JobParserSummary(
                    parser_version_id=lpv.id,
                    format_name=lpv.log_format.name,
                    version=lpv.version,
                    generation_source=lpv.generation_source,
                    role=link.role,
                    matched_records=link.matched_records,
                )
            )

    return ProcessingJobResponse(
        id=job.id,
        uploaded_file_id=job.uploaded_file_id,
        original_filename=uf.original_filename if uf else None,
        file_size=uf.file_size if uf else None,
        parser_version_id=job.parser_version_id,
        format_name=pv.log_format.name if pv and pv.log_format else (uf.detected_format if uf else None),
        parser_version=pv.version if pv else None,
        generation_source=pv.generation_source if pv else None,
        run_id=job.run_id,
        status=job.status,
        current_stage=job.current_stage,
        progress=job.progress,
        total_records=job.total_records,
        parsed_records=job.parsed_records,
        rejected_records=job.rejected_records,
        parsing_success_rate=job.parsing_success_rate,
        llm_invocation_count=job.llm_invocation_count,
        parser_reused=job.parser_reused,
        format_drift_detected=job.format_drift_detected,
        output_csv_path=job.output_csv_path,
        rejection_file_path=job.rejection_file_path,
        exploration_report_path=job.exploration_report_path,
        exploration_md_path=job.exploration_md_path,
        profile_json_path=job.profile_json_path,
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        duration_seconds=duration_sec,
        parsers_used=parsers_used,
    )


def _load_job_or_404(db: Session, job_id: str) -> ProcessingJob:
    job = db.scalar(
        select(ProcessingJob)
        .options(
            selectinload(ProcessingJob.uploaded_file),
            selectinload(ProcessingJob.parser_version).selectinload(ParserVersion.log_format),
            selectinload(ProcessingJob.parser_links)
            .selectinload(ProcessingJobParser.parser_version)
            .selectinload(ParserVersion.log_format),
        )
        .where(ProcessingJob.id == job_id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail=f"Processing job '{job_id}' not found")
    return job


@router.get("", response_model=PaginatedJobsResponse)
def list_jobs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> PaginatedJobsResponse:
    base_q = select(ProcessingJob)
    count_q = select(func.count(ProcessingJob.id))
    if status_filter:
        base_q = base_q.where(ProcessingJob.status == status_filter)
        count_q = count_q.where(ProcessingJob.status == status_filter)

    total = db.scalar(count_q) or 0
    jobs = db.scalars(
        base_q.options(
            selectinload(ProcessingJob.uploaded_file),
            selectinload(ProcessingJob.parser_version).selectinload(ParserVersion.log_format),
            selectinload(ProcessingJob.parser_links)
            .selectinload(ProcessingJobParser.parser_version)
            .selectinload(ParserVersion.log_format),
        )
        .order_by(ProcessingJob.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedJobsResponse(
        items=[serialize_job(j) for j in jobs],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{job_id}", response_model=ProcessingJobResponse)
def get_job(job_id: str, db: Session = Depends(get_db)) -> ProcessingJobResponse:
    job = _load_job_or_404(db, job_id)
    return serialize_job(job)


@router.get("/{job_id}/events")
async def stream_job_events(job_id: str, db: Session = Depends(get_db)) -> StreamingResponse:
    job = _load_job_or_404(db, job_id)
    initial_payload = serialize_job(job).model_dump(mode="json")

    async def event_generator():
        yield f"data: {json.dumps(initial_payload)}\n\n"
        if initial_payload["status"] in TERMINAL_STATUSES:
            return

        last_sig = (
            initial_payload["status"],
            initial_payload["current_stage"],
            initial_payload["progress"],
            initial_payload["parsed_records"],
        )
        session_factory = get_session_factory()
        for _ in range(300):  # up to ~120s
            await asyncio.sleep(0.4)
            with session_factory() as s:
                fresh = _load_job_or_404(s, job_id)
                payload = serialize_job(fresh).model_dump(mode="json")
            sig = (
                payload["status"],
                payload["current_stage"],
                payload["progress"],
                payload["parsed_records"],
            )
            if sig != last_sig:
                last_sig = sig
                yield f"data: {json.dumps(payload)}\n\n"
            if payload["status"] in TERMINAL_STATUSES:
                return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/{job_id}/results")
def get_job_results(job_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    job = _load_job_or_404(db, job_id)
    job_data = serialize_job(job).model_dump(mode="json")

    dynamic_fields: List[Dict[str, Any]] = []
    if job.parser_version_id:
        pfs = db.scalars(
            select(ParserField)
            .options(selectinload(ParserField.schema_field))
            .where(ParserField.parser_version_id == job.parser_version_id)
        ).all()
        for pf in pfs:
            if pf.schema_field and not pf.schema_field.is_canonical:
                dynamic_fields.append(
                    {
                        "field_name": pf.schema_field.field_name,
                        "data_type": pf.schema_field.data_type,
                        "unit": pf.schema_field.unit,
                        "category": pf.schema_field.field_category,
                        "description": pf.schema_field.description,
                        "extraction_rule": pf.extraction_rule,
                    }
                )

    profile: Dict[str, Any] = {}
    if job.profile_json_path and Path(job.profile_json_path).exists():
        profile = json.loads(Path(job.profile_json_path).read_text(encoding="utf-8"))

    preview_rows: List[Dict[str, Any]] = []
    dynamic_attribute_keys: List[str] = [d["field_name"] for d in dynamic_fields]
    if job.output_csv_path and Path(job.output_csv_path).exists():
        csv_p = Path(job.output_csv_path)
        with csv_p.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader):
                if idx < 25:
                    preview_rows.append(row)
                else:
                    break
        dynamic_attribute_keys = collect_dynamic_attribute_keys(csv_p, dynamic_attribute_keys)

    return {
        "job": job_data,
        "profile": profile,
        "newly_discovered_fields": dynamic_fields,
        "dynamic_attribute_keys": dynamic_attribute_keys,
        "preview_rows": preview_rows,
    }


@router.get("/{job_id}/download")
def download_job_csv(
    job_id: str,
    mode: str = Query(default="canonical", pattern="^(canonical|extended)$"),
    db: Session = Depends(get_db),
):
    job = _load_job_or_404(db, job_id)
    if not job.output_csv_path or not Path(job.output_csv_path).exists():
        raise HTTPException(status_code=404, detail="Processed CSV artifact is not available for this job")

    csv_path = Path(job.output_csv_path)
    base_stem = Path(job.uploaded_file.original_filename).stem if job.uploaded_file else job.id

    if mode == "canonical":
        return FileResponse(
            path=str(csv_path),
            media_type="text/csv",
            filename=f"{base_stem}_{job.id[:8]}_canonical.csv",
        )

    declared_dyn: List[str] = []
    if job.parser_version_id:
        pfs = db.scalars(
            select(ParserField)
            .options(selectinload(ParserField.schema_field))
            .where(ParserField.parser_version_id == job.parser_version_id)
        ).all()
        declared_dyn = [
            pf.schema_field.field_name
            for pf in pfs
            if pf.schema_field and not pf.schema_field.is_canonical
        ]

    return StreamingResponse(
        stream_extended_csv(csv_path, declared_dynamic_keys=declared_dyn),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{base_stem}_{job.id[:8]}_extended.csv"'
        },
    )


@router.get("/{job_id}/rejections")
def get_job_rejections(
    job_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    download: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    job = _load_job_or_404(db, job_id)
    if not job.rejection_file_path or not Path(job.rejection_file_path).exists():
        if download:
            raise HTTPException(status_code=404, detail="Rejection file not available")
        return {"items": [], "total": 0, "page": page, "page_size": page_size}

    rej_path = Path(job.rejection_file_path)
    if download:
        return FileResponse(
            path=str(rej_path),
            media_type="application/x-ndjson",
            filename=f"{job.id[:8]}.rejects.jsonl",
        )

    items: List[Dict[str, Any]] = []
    total = 0
    start = (page - 1) * page_size
    end = start + page_size
    with rej_path.open("r", encoding="utf-8", errors="replace") as f:
        for idx, line in enumerate(f):
            if not line.strip():
                continue
            total += 1
            if start <= idx < end:
                try:
                    items.append(json.loads(line))
                except ValueError:
                    items.append({"line_number": idx + 1, "reason": "Malformed JSONL", "raw_log": line})

    return {"items": items, "total": total, "page": page, "page_size": page_size}
