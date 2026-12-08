"""LLM-powered parser discovery service with held-out validation and bounded refinement."""
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.llm.prompts.parser_discovery import build_discovery_messages
from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider
from app.llm.sanitizer import prepare_llm_sample_lines
from app.models.log_format import LogFormat
from app.models.parser_validation_run import LLMDiscoveryRun
from app.models.parser_version import ParserVersion
from app.schemas.parser_config import ParserConfig, ValidationReport
from app.services.ingestion.sampler import SamplerService
from app.services.parser_registry.service import ParserRegistryService
from app.services.parser_validation.validator import ParserValidator


@dataclass
class DiscoveryResult:
    success: bool
    parser_version: Optional[ParserVersion] = None
    validation_report: Optional[ValidationReport] = None
    llm_invocations: int = 0
    error_message: Optional[str] = None
    discovery_run_ids: List[str] = field(default_factory=list)


class LLMDiscoveryService:
    """Discovers, validates on held-out samples, refines (max 3 attempts), and persists parsers."""

    def __init__(
        self,
        db: Session,
        provider: Optional[BaseLLMProvider] = None,
        max_attempts: Optional[int] = None,
        threshold: Optional[float] = None,
    ):
        self.db = db
        self.settings = get_settings()
        self.provider = provider
        self.max_attempts = max_attempts or self.settings.max_llm_refinements
        self.threshold = threshold if threshold is not None else self.settings.parser_validation_threshold
        self.validator = ParserValidator(threshold=self.threshold)
        self.registry = ParserRegistryService(db)

    def _get_provider(self) -> BaseLLMProvider:
        if self.provider is None:
            self.provider = get_llm_provider()
        return self.provider

    def discover_and_register(
        self,
        sample_lines: List[str],
        format_characteristics: Dict[str, Any],
        processing_job_id: Optional[str] = None,
    ) -> DiscoveryResult:
        """Run bounded LLM discovery with held-out validation and audit persistence."""
        try:
            provider = self._get_provider()
        except LLMProviderError as exc:
            return DiscoveryResult(success=False, error_message=str(exc))

        gen_lines_raw, heldout_lines = SamplerService.split_generation_and_heldout(
            sample_lines, max_generation_lines=self.settings.max_llm_sample_lines
        )
        llm_sample = prepare_llm_sample_lines(gen_lines_raw)
        existing_names = list(self.db.scalars(select(LogFormat.name)).all())

        last_raw_json: Optional[Dict[str, Any]] = None
        last_report: Optional[ValidationReport] = None
        last_error: Optional[str] = None
        last_config: Optional[ParserConfig] = None
        run_ids: List[str] = []
        invocations = 0

        for attempt in range(1, self.max_attempts + 1):
            messages = build_discovery_messages(
                sample_lines=llm_sample,
                format_characteristics=format_characteristics,
                existing_format_names=existing_names,
                previous_attempt=last_raw_json,
                validation_report=last_report,
                parse_error=last_error,
            )

            t0 = time.perf_counter()
            try:
                completion = provider.generate_json(messages)
            except LLMProviderError as exc:
                duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                invocations += 1
                run = LLMDiscoveryRun(
                    processing_job_id=processing_job_id,
                    llm_provider=provider.provider_name,
                    llm_model=provider.model_name,
                    attempt_number=attempt,
                    duration_ms=duration_ms,
                    validation_status="error",
                    error_summary=str(exc),
                )
                self.db.add(run)
                self.db.commit()
                run_ids.append(run.id)
                return DiscoveryResult(
                    success=False,
                    llm_invocations=invocations,
                    error_message=str(exc),
                    discovery_run_ids=run_ids,
                )

            invocations += 1
            last_raw_json = completion.parsed_json
            last_error = None

            # Validate JSON -> Pydantic ParserConfig
            try:
                cfg = ParserConfig.model_validate(completion.parsed_json)
            except (ValidationError, ValueError) as exc:
                last_error = f"Pydantic schema validation failed: {exc}"
                last_report = None
                run = LLMDiscoveryRun(
                    processing_job_id=processing_job_id,
                    llm_provider=completion.provider,
                    llm_model=completion.model,
                    attempt_number=attempt,
                    duration_ms=completion.duration_ms,
                    prompt_tokens=completion.prompt_tokens,
                    completion_tokens=completion.completion_tokens,
                    total_tokens=completion.total_tokens,
                    validation_status="rejected_validation",
                    error_summary=last_error,
                    raw_response=completion.parsed_json,
                )
                self.db.add(run)
                self.db.commit()
                run_ids.append(run.id)
                continue

            # If a built-in format name collides with a new unseen format, disambiguate cleanly
            if cfg.format_name in existing_names:
                existing_fmt = self.db.scalar(
                    select(LogFormat).where(LogFormat.name == cfg.format_name)
                )
                if existing_fmt and existing_fmt.source_type == "builtin":
                    cfg.format_name = f"discovered_{cfg.format_name}"

            # Validate against held-out lines NOT sent to LLM
            report, _ = self.validator.validate(cfg, heldout_lines, check_dynamic_presence=True)
            last_report = report
            last_config = cfg

            # If core parser passed >= threshold, prune any proposed dynamic field that had 0 matches
            # across BOTH heldout and full sample so we only register verified fields.
            if report.accepted and cfg.new_fields:
                full_report, _ = self.validator.validate(
                    cfg, sample_lines, check_dynamic_presence=True
                )
                valid_dyn = [
                    d
                    for d in cfg.new_fields
                    if full_report.dynamic_field_coverage.get(d.name, {}).get("matched_count", 0) > 0
                ]
                if len(valid_dyn) != len(cfg.new_fields):
                    cfg.new_fields = valid_dyn
                    report, _ = self.validator.validate(cfg, heldout_lines, check_dynamic_presence=True)
                    last_report = report
                    last_config = cfg

            if report.accepted:
                pv, _ = self.registry.register_parser(
                    config=cfg,
                    validation_report=report,
                    generation_source="llm",
                    status="active",
                    llm_provider=completion.provider,
                    llm_model=completion.model,
                    processing_job_id=processing_job_id,
                )
                run = LLMDiscoveryRun(
                    processing_job_id=processing_job_id,
                    log_format_id=pv.log_format_id,
                    parser_version_id=pv.id,
                    llm_provider=completion.provider,
                    llm_model=completion.model,
                    attempt_number=attempt,
                    duration_ms=completion.duration_ms,
                    prompt_tokens=completion.prompt_tokens,
                    completion_tokens=completion.completion_tokens,
                    total_tokens=completion.total_tokens,
                    validation_status="accepted",
                    validation_score=report.validation_score,
                    raw_response=completion.parsed_json,
                )
                self.db.add(run)
                self.db.commit()
                run_ids.append(run.id)
                return DiscoveryResult(
                    success=True,
                    parser_version=pv,
                    validation_report=report,
                    llm_invocations=invocations,
                    discovery_run_ids=run_ids,
                )

            # Validation failed -> audit this attempt and refine on next loop
            last_error = "; ".join(report.errors) if report.errors else "Below validation threshold"
            run = LLMDiscoveryRun(
                processing_job_id=processing_job_id,
                llm_provider=completion.provider,
                llm_model=completion.model,
                attempt_number=attempt,
                duration_ms=completion.duration_ms,
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                total_tokens=completion.total_tokens,
                validation_status="rejected_validation",
                validation_score=report.validation_score,
                error_summary=last_error,
                raw_response=completion.parsed_json,
            )
            self.db.add(run)
            self.db.commit()
            run_ids.append(run.id)

        # All attempts exhausted: persist latest candidate as 'needs_review' (NOT active) for auditability
        if last_config is not None and last_report is not None:
            pv, _ = self.registry.register_parser(
                config=last_config,
                validation_report=last_report,
                generation_source="llm",
                status="needs_review",
                llm_provider=provider.provider_name,
                llm_model=provider.model_name,
                processing_job_id=processing_job_id,
            )
            return DiscoveryResult(
                success=False,
                parser_version=pv,
                validation_report=last_report,
                llm_invocations=invocations,
                error_message=(
                    f"LLM parser discovery failed validation after {self.max_attempts} attempts "
                    f"(score={last_report.validation_score:.2%}). Marked as 'needs_review'."
                ),
                discovery_run_ids=run_ids,
            )

        return DiscoveryResult(
            success=False,
            llm_invocations=invocations,
            error_message=(
                f"LLM parser discovery failed after {self.max_attempts} attempts: {last_error or 'Invalid configuration'}"
            ),
            discovery_run_ids=run_ids,
        )
