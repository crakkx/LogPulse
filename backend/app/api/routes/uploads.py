"""File upload and processing trigger endpoints."""
import hashlib
import uuid
from pathlib import Path
from typing import Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile as FastAPIUploadFile,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import safe_join, sanitize_filename, validate_text_log_sample
from app.db.session import get_db
from app.models.processing_job import ProcessingJob
from app.models.uploaded_file import UploadedFile
from app.schemas.api import (
    PaginatedUploadsResponse,
    ProcessingJobResponse,
    ProcessJobRequest,
    UploadResponse,
)
from app.workers.queue import enqueue_processing_job

router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])


def _to_upload_response(
    uf: UploadedFile,
    duplicate_of_file_id: Optional[str] = None,
    job_id: Optional[str] = None,
) -> UploadResponse:
    return UploadResponse(
        id=uf.id,
        original_filename=uf.original_filename,
        stored_path=uf.stored_path,
        file_size=uf.file_size,
        file_hash=uf.file_hash,
        detected_format=uf.detected_format,
        uploaded_at=uf.uploaded_at,
        duplicate_of_file_id=duplicate_of_file_id,
        job_id=job_id,
    )


@router.post("", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_log_file(
    background_tasks: BackgroundTasks,
    file: FastAPIUploadFile = File(...),
    auto_process: bool = Form(default=False),
    run_id: Optional[str] = Form(default=None),
    parser_version_id: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
) -> UploadResponse:
    settings = get_settings()
    settings.ensure_data_dirs()

    safe_name = sanitize_filename(file.filename or "uploaded.log")
    file_id = str(uuid.uuid4())
    dest_path = safe_join(settings.raw_dir, f"{file_id}_{safe_name}")

    hasher = hashlib.sha256()
    total_bytes = 0
    header_sample = b""
    chunk_size = 1024 * 1024

    try:
        with dest_path.open("wb") as out:
            while True:
                chunk = await file.read(chunk_size)
                if not chunk:
                    break
                if total_bytes == 0:
                    header_sample = chunk[:4096]
                    validate_text_log_sample(header_sample, safe_name)
                total_bytes += len(chunk)
                if total_bytes > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"File exceeds maximum allowed upload size of {settings.max_upload_size_mb} MB",
                    )
                hasher.update(chunk)
                out.write(chunk)

        if total_bytes == 0:
            validate_text_log_sample(b"", safe_name)
    except HTTPException:
        if dest_path.exists():
            dest_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if dest_path.exists():
            dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Upload failed: {exc}") from exc

    file_hash = hasher.hexdigest()
    prior_same = db.scalar(
        select(UploadedFile)
        .where(UploadedFile.file_hash == file_hash)
        .order_by(UploadedFile.uploaded_at.desc())
    )

    uf = UploadedFile(
        id=file_id,
        original_filename=safe_name,
        stored_path=str(dest_path),
        file_size=total_bytes,
        file_hash=file_hash,
        detected_format=prior_same.detected_format if prior_same else None,
    )
    db.add(uf)
    db.commit()
    db.refresh(uf)

    job_id: Optional[str] = None
    if auto_process:
        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id=(run_id or Path(safe_name).stem)[:128],
            status="queued",
            current_stage="queued",
            progress=0.0,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        job_id = job.id
        enqueue_processing_job(
            job_id=job.id,
            manual_parser_version_id=parser_version_id,
            background_tasks=background_tasks,
        )

    return _to_upload_response(
        uf,
        duplicate_of_file_id=prior_same.id if prior_same else None,
        job_id=job_id,
    )


@router.get("", response_model=PaginatedUploadsResponse)
def list_uploads(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedUploadsResponse:
    total = db.scalar(select(func.count(UploadedFile.id))) or 0
    rows = db.scalars(
        select(UploadedFile)
        .order_by(UploadedFile.uploaded_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return PaginatedUploadsResponse(
        items=[_to_upload_response(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{file_id}", response_model=UploadResponse)
def get_upload(file_id: str, db: Session = Depends(get_db)) -> UploadResponse:
    uf = db.scalar(select(UploadedFile).where(UploadedFile.id == file_id))
    if uf is None:
        raise HTTPException(status_code=404, detail=f"Uploaded file '{file_id}' not found")
    return _to_upload_response(uf)


@router.post(
    "/{file_id}/process",
    response_model=ProcessingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def trigger_processing(
    file_id: str,
    background_tasks: BackgroundTasks,
    payload: Optional[ProcessJobRequest] = None,
    db: Session = Depends(get_db),
) -> ProcessingJobResponse:
    uf = db.scalar(select(UploadedFile).where(UploadedFile.id == file_id))
    if uf is None:
        raise HTTPException(status_code=404, detail=f"Uploaded file '{file_id}' not found")

    req = payload or ProcessJobRequest()
    run_id = (req.run_id or Path(uf.original_filename).stem)[:128]

    job = ProcessingJob(
        uploaded_file_id=uf.id,
        run_id=run_id,
        status="queued",
        current_stage="queued",
        progress=0.0,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    enqueue_processing_job(
        job_id=job.id,
        manual_parser_version_id=req.parser_version_id,
        force_rediscover=req.force_rediscover,
        background_tasks=background_tasks,
    )

    return ProcessingJobResponse(
        id=job.id,
        uploaded_file_id=job.uploaded_file_id,
        original_filename=uf.original_filename,
        file_size=uf.file_size,
        parser_version_id=job.parser_version_id,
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
        created_at=job.created_at,
    )
