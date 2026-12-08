"""End-to-end processing pipeline orchestrating sampling, detection, LLM discovery, extraction, and exploration."""
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import redis
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.llm.discovery import LLMDiscoveryService
from app.llm.providers.base import BaseLLMProvider
from app.models.log_format import LogFormat
from app.models.parser_version import ParserVersion
from app.models.processing_job import ProcessingJob, ProcessingJobParser
from app.models.schema_field import ParserField, SchemaField
from app.models.uploaded_file import UploadedFile
from app.parsers.generic import CompiledParser, extract_file_with_parsers
from app.schemas.parser_config import ParserConfig
from app.services.exploration.service import ExplorationService
from app.services.format_detection.detector import FormatDetectionService
from app.services.ingestion.sampler import SamplerService
from app.services.parser_registry.service import ParserRegistryService


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _publish_job_event(job: ProcessingJob, extra: Optional[Dict[str, Any]] = None) -> None:
    """Best-effort Redis pub/sub progress notification for SSE listeners."""
    settings = get_settings()
    try:
        r = redis.from_url(settings.redis_url, socket_connect_timeout=0.5, socket_timeout=0.5)
        payload = {
            "job_id": job.id,
            "status": job.status,
            "current_stage": job.current_stage,
            "progress": job.progress,
            "total_records": job.total_records,
            "parsed_records": job.parsed_records,
            "rejected_records": job.rejected_records,
            "parser_reused": job.parser_reused,
            "llm_invocation_count": job.llm_invocation_count,
            "format_drift_detected": job.format_drift_detected,
            "error_message": job.error_message,
        }
        if extra:
            payload.update(extra)
        r.publish(f"logpulse:job:{job.id}", json.dumps(payload))
        r.close()
    except Exception:
        pass


def execute_processing_job(
    db: Session,
    job_id: str,
    manual_parser_version_id: Optional[str] = None,
    force_rediscover: bool = False,
    llm_provider_override: Optional[BaseLLMProvider] = None,
) -> ProcessingJob:
    """Execute all processing stages for a queued ProcessingJob synchronously inside worker or test."""
    settings = get_settings()
    settings.ensure_data_dirs()

    job = db.scalar(
        select(ProcessingJob)
        .options(selectinload(ProcessingJob.uploaded_file))
        .where(ProcessingJob.id == job_id)
    )
    if job is None:
        raise ValueError(f"ProcessingJob '{job_id}' not found")

    uploaded_file: UploadedFile = job.uploaded_file
    input_path = Path(uploaded_file.stored_path)
    if not input_path.exists():
        job.status = "failed"
        job.current_stage = "failed"
        job.error_message = f"Stored upload file not found at '{input_path}'"
        job.completed_at = _utcnow()
        db.commit()
        _publish_job_event(job)
        return job

    def set_stage(status: str, stage: str, progress: float, extra: Optional[Dict[str, Any]] = None) -> None:
        job.status = status
        job.current_stage = stage
        job.progress = round(progress, 2)
        db.commit()
        _publish_job_event(job, extra=extra)

    try:
        job.started_at = _utcnow()
        set_stage("sampling", "sampling", 10.0)

        # 1. Sample representative lines
        sampler = SamplerService()
        sample_info = sampler.sample_file(input_path)
        sample_lines: List[str] = sample_info["sample_lines"]  # type: ignore[assignment]
        if not sample_lines:
            raise ValueError("Uploaded log file contains no non-empty log lines.")

        # 2. Format Detection & Existing Parser Lookup
        set_stage("detecting_format", "format_detection", 25.0)
        detector = FormatDetectionService(db)
        registry = ParserRegistryService(db)

        selected_pvs: List[ParserVersion] = []
        parser_reused = False
        llm_calls = 0

        if not force_rediscover or manual_parser_version_id:
            detection = detector.detect(
                sample_lines=sample_lines,
                file_hash=uploaded_file.file_hash,
                manual_parser_version_id=manual_parser_version_id,
            )
        else:
            detection = None

        if detection is not None and detection.matched and detection.primary_parser is not None:
            selected_pvs = [detection.primary_parser, *detection.variant_parsers]
            parser_reused = True
            set_stage(
                "validating_parser",
                "existing_parser_matched",
                55.0,
                extra={"detected_format": detection.primary_parser.log_format.name},
            )
        else:
            # 3. LLM Discovery Fallback on unmatched sample lines
            set_stage("discovering_parser", "llm_discovery", 40.0)
            target_sample = (
                detection.unmatched_lines
                if detection is not None and detection.unmatched_lines
                else sample_lines
            )
            format_chars = {
                "filename": uploaded_file.original_filename,
                "file_size_bytes": sample_info["file_size"],
                "distinct_structural_clusters": sample_info["distinct_clusters"],
                "is_mixed_format_candidate": bool(detection and detection.variant_parsers),
            }
            discovery = LLMDiscoveryService(db, provider=llm_provider_override)
            disc_result = discovery.discover_and_register(
                sample_lines=target_sample,
                format_characteristics=format_chars,
                processing_job_id=job.id,
            )
            llm_calls = disc_result.llm_invocations
            job.llm_invocation_count = llm_calls
            db.commit()

            if not disc_result.success or disc_result.parser_version is None:
                job.status = "failed"
                job.current_stage = "validation_failed"
                job.error_message = disc_result.error_message or "LLM parser discovery failed validation."
                if disc_result.parser_version is not None:
                    job.parser_version_id = disc_result.parser_version.id
                job.completed_at = _utcnow()
                db.commit()
                _publish_job_event(job)
                return job

            discovered_pv = db.scalar(
                select(ParserVersion)
                .options(selectinload(ParserVersion.log_format))
                .where(ParserVersion.id == disc_result.parser_version.id)
            )
            assert discovered_pv is not None
            if detection and detection.variant_parsers:
                selected_pvs = [*detection.variant_parsers, discovered_pv]
            else:
                selected_pvs = [discovered_pv]
            # Check if deduplication reused an existing identical fingerprint!
            parser_reused = discovered_pv.reuse_count > 0 or (
                discovered_pv.generation_source != "llm"
            )
            set_stage("validating_parser", "rule_validation", 55.0)

        primary_pv = selected_pvs[0]
        job.parser_version_id = primary_pv.id
        job.parser_reused = parser_reused
        uploaded_file.detected_format = (
            "mixed:" + "+".join(pv.log_format.name for pv in selected_pvs)
            if len(selected_pvs) > 1
            else primary_pv.log_format.name
        )
        if parser_reused:
            for pv in selected_pvs:
                registry.increment_reuse(pv)
        db.commit()

        # 4. Full-file deterministic streaming extraction
        set_stage("extracting", "full_extraction", 60.0)
        compiled_parsers = [
            CompiledParser(ParserConfig.model_validate(pv.parser_configuration))
            for pv in selected_pvs
        ]
        run_id = job.run_id or Path(uploaded_file.original_filename).stem
        output_csv_path = settings.processed_dir / f"{job.id}.csv"
        rejection_file_path = settings.rejected_dir / f"{job.id}.rejects.jsonl"
        profile_json_path = settings.processed_dir / f"{job.id}.profile.json"
        exploration_json_path = settings.reports_dir / f"{job.id}.exploration.json"
        exploration_md_path = settings.reports_dir / f"{job.id}.exploration.md"

        file_size = max(1, int(sample_info["file_size"]))  # type: ignore[arg-type]

        def on_progress(lines_seen: int, parsed: int, rejected: int, bytes_done: int) -> None:
            pct = 60.0 + min(28.0, 28.0 * (bytes_done / file_size))
            job.total_records = lines_seen
            job.parsed_records = parsed
            job.rejected_records = rejected
            job.progress = round(pct, 2)
            db.commit()
            _publish_job_event(job)

        profile = extract_file_with_parsers(
            input_path=input_path,
            output_csv_path=output_csv_path,
            rejection_file_path=rejection_file_path,
            profile_json_path=profile_json_path,
            parsers=compiled_parsers,
            run_id=run_id,
            progress_callback=on_progress,
        )

        # Save mixed/primary parser associations with matched counts
        existing_links = db.scalars(
            select(ProcessingJobParser).where(ProcessingJobParser.processing_job_id == job.id)
        ).all()
        for link in existing_links:
            db.delete(link)
        db.flush()

        formats_matched = profile.get("formats_matched", {})
        for idx, pv in enumerate(selected_pvs):
            fmt_name = pv.log_format.name
            db.add(
                ProcessingJobParser(
                    processing_job_id=job.id,
                    parser_version_id=pv.id,
                    role="primary" if idx == 0 else "variant",
                    matched_records=int(formats_matched.get(fmt_name, 0)),
                )
            )

        total_records = int(profile.get("input_lines", 0))
        parsed_records = int(profile.get("parsed", 0))
        rejected_records = int(profile.get("rejected", 0))
        parse_rate = float(profile.get("parse_rate") or 0.0)

        job.total_records = total_records
        job.parsed_records = parsed_records
        job.rejected_records = rejected_records
        job.parsing_success_rate = round(parse_rate, 6)
        job.output_csv_path = str(output_csv_path)
        job.rejection_file_path = str(rejection_file_path)
        job.profile_json_path = str(profile_json_path)

        # Format Drift Monitoring
        drift_detected = (
            total_records >= 20 and parse_rate < settings.format_drift_threshold
        )
        job.format_drift_detected = drift_detected
        if drift_detected:
            job.error_message = (
                f"Format drift detected: full-file parsing coverage was {parse_rate:.2%} "
                f"({parsed_records}/{total_records} records), below drift threshold "
                f"{settings.format_drift_threshold:.0%}. Inspect rejected records for unseen log variants."
            )

        # 5. Dataset Exploration Engine
        set_stage("exploring", "dataset_exploration", 92.0)

        # Collect dynamic field descriptions from schema registry for metrics
        dyn_descs: Dict[str, str] = {}
        for pv in selected_pvs:
            p_fields = db.scalars(
                select(ParserField)
                .options(selectinload(ParserField.schema_field))
                .where(ParserField.parser_version_id == pv.id)
            ).all()
            for pf in p_fields:
                if pf.schema_field and not pf.schema_field.is_canonical:
                    unit_suffix = f" ({pf.schema_field.unit})" if pf.schema_field.unit else ""
                    dyn_descs[pf.schema_field.field_name] = (
                        f"{pf.schema_field.description}{unit_suffix}"
                    )

        ExplorationService.generate_report(
            csv_path=output_csv_path,
            output_json_path=exploration_json_path,
            output_md_path=exploration_md_path,
            profile=profile,
            format_description=primary_pv.log_format.description,
            dynamic_metric_descriptions=dyn_descs,
        )

        job.exploration_report_path = str(exploration_json_path)
        job.exploration_md_path = str(exploration_md_path)
        job.completed_at = _utcnow()
        final_status = "completed_with_warnings" if drift_detected else "completed"
        set_stage(final_status, "completed", 100.0)
        return job

    except Exception as exc:
        job.status = "failed"
        job.current_stage = "failed"
        job.error_message = str(exc)
        job.completed_at = _utcnow()
        db.commit()
        _publish_job_event(job)
        return job
