"""Parser registry inspection, version management, activation, and sandbox validation routes."""
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.models.log_format import LogFormat
from app.models.parser_version import ParserVersion
from app.parsers.generic import CompiledParser
from app.schemas.api import (
    ParserDetailResponse,
    ParserVersionSummary,
    SandboxValidateRequest,
    SandboxValidateResponse,
)
from app.schemas.parser_config import ParserConfig
from app.services.parser_registry.service import ParserRegistryService
from app.services.parser_validation.validator import ParserValidator

router = APIRouter(prefix="/api/v1/parsers", tags=["parsers"])


@router.get("", response_model=List[ParserVersionSummary])
def list_parsers(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    svc = ParserRegistryService(db)
    return svc.list_parsers()


@router.get("/{parser_id}", response_model=ParserDetailResponse)
def get_parser(parser_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    svc = ParserRegistryService(db)
    try:
        return svc.get_parser_detail(parser_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{parser_id}/versions", response_model=List[ParserVersionSummary])
def get_parser_versions(parser_id: str, db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    svc = ParserRegistryService(db)
    try:
        return svc.list_versions(parser_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{parser_id}/validate", response_model=SandboxValidateResponse)
def validate_parser_sandbox(
    parser_id: str,
    payload: SandboxValidateRequest,
    db: Session = Depends(get_db),
) -> SandboxValidateResponse:
    """Test a registered parser (or specific version) against user-supplied sample log lines."""
    pv: ParserVersion | None = None
    if payload.version_id:
        pv = db.scalar(
            select(ParserVersion)
            .options(selectinload(ParserVersion.log_format))
            .where(ParserVersion.id == payload.version_id)
        )
    else:
        pv = db.scalar(
            select(ParserVersion)
            .options(selectinload(ParserVersion.log_format))
            .where(ParserVersion.id == parser_id)
        )
        if pv is None:
            fmt = db.scalar(
                select(LogFormat)
                .options(selectinload(LogFormat.versions))
                .where(LogFormat.id == parser_id)
            )
            if fmt and fmt.versions:
                pv = next((v for v in fmt.versions if v.status == "active"), fmt.versions[0])

    if pv is None:
        raise HTTPException(status_code=404, detail=f"Parser '{parser_id}' not found")

    cfg = ParserConfig.model_validate(pv.parser_configuration)
    validator = ParserValidator()
    report, compiled = validator.validate(cfg, payload.sample_lines, check_dynamic_presence=False)

    preview: List[Dict[str, Any]] = []
    if compiled is not None:
        for idx, line in enumerate(payload.sample_lines[:25], 1):
            clean = line.rstrip("\r\n")
            if not clean.strip():
                continue
            try:
                parsed = compiled.parse_record(clean, "sandbox", "sandbox.log", idx)
                preview.append({"line_number": idx, "matched": True, "record": parsed})
            except Exception as exc:
                preview.append({"line_number": idx, "matched": False, "error": str(exc), "raw_log": clean})

    return SandboxValidateResponse(
        parser_version_id=pv.id,
        format_name=pv.log_format.name if pv.log_format else cfg.format_name,
        version=pv.version,
        validation_report=report.model_dump(mode="json"),
        extracted_preview=preview,
    )


@router.post("/{parser_id}/activate", response_model=ParserVersionSummary)
def activate_parser(parser_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    svc = ParserRegistryService(db)
    try:
        pv = svc.activate_version(parser_id)
        detail = svc.get_parser_detail(pv.log_format_id)
        if detail["active_version"]:
            return detail["active_version"]
        raise HTTPException(status_code=404, detail="Activated version not found")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
