"""Parser registry service with pattern deduplication and version lifecycle management."""
import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.log_format import LogFormat
from app.models.parser_validation_run import LLMDiscoveryRun, ParserValidationRun
from app.models.parser_version import ParserVersion
from app.models.schema_field import ParserField
from app.schemas.parser_config import ParserConfig, ValidationReport
from app.services.schema_registry.service import SchemaRegistryService


def compute_format_signature(config: ParserConfig) -> str:
    payload = {
        "parser_type": config.parser_type,
        "signatures": sorted(config.format_signatures),
        "header_pattern": config.header_pattern or "",
        "json_required_keys": sorted(config.json_required_keys),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:48]


class ParserRegistryService:
    """Persists, deduplicates, retrieves, and activates versioned parser configurations."""

    def __init__(self, db: Session):
        self.db = db
        self.schema_registry = SchemaRegistryService(db)

    def find_by_fingerprint(self, fingerprint: str, active_only: bool = True) -> Optional[ParserVersion]:
        stmt = (
            select(ParserVersion)
            .options(selectinload(ParserVersion.log_format))
            .where(ParserVersion.pattern_fingerprint == fingerprint)
        )
        if active_only:
            stmt = stmt.where(ParserVersion.status == "active")
        return self.db.scalar(stmt.order_by(ParserVersion.created_at.desc()))

    def register_parser(
        self,
        config: ParserConfig,
        validation_report: ValidationReport,
        generation_source: str,
        status: str = "active",
        llm_provider: Optional[str] = None,
        llm_model: Optional[str] = None,
        processing_job_id: Optional[str] = None,
    ) -> Tuple[ParserVersion, bool]:
        """Persist a parser version, preventing duplicate regex patterns in the registry.

        Returns (parser_version, created_new).
        """
        fingerprint = config.compute_fingerprint()

        # Deduplicate active patterns so uploading identical/equivalent formats never spawns duplicate regexes
        if status == "active":
            existing_same = self.find_by_fingerprint(fingerprint, active_only=True)
            if existing_same is not None:
                return existing_same, False

        # Find or create LogFormat
        log_format = self.db.scalar(
            select(LogFormat).where(LogFormat.name == config.format_name)
        )
        if log_format is None:
            log_format = LogFormat(
                name=config.format_name,
                description=config.description,
                format_signature=compute_format_signature(config),
                source_type=generation_source,
                active=True,
            )
            self.db.add(log_format)
            self.db.flush()
        else:
            # Check if this format already has a version with exact same fingerprint
            same_ver = self.db.scalar(
                select(ParserVersion).where(
                    ParserVersion.log_format_id == log_format.id,
                    ParserVersion.pattern_fingerprint == fingerprint,
                )
            )
            if same_ver is not None:
                if status == "active" and same_ver.status != "active":
                    self.activate_version(same_ver.id)
                return same_ver, False

        max_ver = self.db.scalar(
            select(func.max(ParserVersion.version)).where(
                ParserVersion.log_format_id == log_format.id
            )
        )
        next_ver = (max_ver or 0) + 1

        if status == "active":
            # Deactivate earlier active versions of the same format
            prev_actives = self.db.scalars(
                select(ParserVersion).where(
                    ParserVersion.log_format_id == log_format.id,
                    ParserVersion.status == "active",
                )
            ).all()
            for pv in prev_actives:
                pv.status = "inactive"

        pv = ParserVersion(
            log_format_id=log_format.id,
            version=next_ver,
            parser_type=config.parser_type,
            parser_configuration=config.model_dump(mode="json"),
            field_mappings=config.field_mappings,
            pattern_fingerprint=fingerprint,
            validation_score=validation_report.validation_score,
            validation_report=validation_report.model_dump(mode="json"),
            generation_source=generation_source,
            llm_provider=llm_provider,
            llm_model=llm_model,
            status=status,
            reuse_count=0,
        )
        self.db.add(pv)
        self.db.flush()

        # Record validation run
        val_run = ParserValidationRun(
            parser_version_id=pv.id,
            processing_job_id=processing_job_id,
            tested_sample_count=validation_report.tested_sample_count,
            passed_sample_count=validation_report.passed_sample_count,
            validation_score=validation_report.validation_score,
            accepted=validation_report.accepted,
            diagnostics=validation_report.model_dump(mode="json"),
        )
        self.db.add(val_run)
        self.db.commit()

        # Only register schema fields & dynamic fields into active registry when accepted/active
        if status == "active":
            dyn_examples = {
                k: v.get("examples", [])
                for k, v in validation_report.dynamic_field_coverage.items()
            }
            self.schema_registry.register_parser_fields(pv, config, dynamic_examples=dyn_examples)

        return pv, True

    def increment_reuse(self, parser_version: ParserVersion) -> None:
        parser_version.reuse_count += 1
        self.db.commit()

    def activate_version(self, parser_id_or_version_id: str) -> ParserVersion:
        pv = self.db.scalar(
            select(ParserVersion)
            .options(selectinload(ParserVersion.log_format))
            .where(ParserVersion.id == parser_id_or_version_id)
        )
        if pv is None:
            # Allow passing log_format_id to activate its latest validated version
            pv = self.db.scalar(
                select(ParserVersion)
                .options(selectinload(ParserVersion.log_format))
                .where(ParserVersion.log_format_id == parser_id_or_version_id)
                .order_by(ParserVersion.version.desc())
            )
        if pv is None:
            raise ValueError(f"Parser '{parser_id_or_version_id}' not found")

        siblings = self.db.scalars(
            select(ParserVersion).where(ParserVersion.log_format_id == pv.log_format_id)
        ).all()
        for s in siblings:
            if s.id == pv.id:
                s.status = "active"
            elif s.status == "active":
                s.status = "inactive"
        pv.log_format.active = True
        self.db.commit()

        cfg = ParserConfig.model_validate(pv.parser_configuration)
        self.schema_registry.register_parser_fields(pv, cfg)
        return pv

    def list_parsers(self) -> List[Dict[str, Any]]:
        formats = self.db.scalars(
            select(LogFormat)
            .options(
                selectinload(LogFormat.versions)
                .selectinload(ParserVersion.parser_fields)
                .selectinload(ParserField.schema_field)
            )
            .order_by(LogFormat.source_type.asc(), LogFormat.name.asc())
        ).all()
        items: List[Dict[str, Any]] = []
        for fmt in formats:
            if not fmt.versions:
                continue
            active_ver = next((v for v in fmt.versions if v.status == "active"), fmt.versions[0])
            items.append(self._serialize_version(fmt, active_ver))
        return items

    def get_parser_detail(self, parser_id: str) -> Dict[str, Any]:
        fmt = self.db.scalar(
            select(LogFormat)
            .options(
                selectinload(LogFormat.versions)
                .selectinload(ParserVersion.parser_fields)
                .selectinload(ParserField.schema_field),
                selectinload(LogFormat.discovery_runs),
            )
            .where(LogFormat.id == parser_id)
        )
        if fmt is None:
            pv = self.db.scalar(
                select(ParserVersion).where(ParserVersion.id == parser_id)
            )
            if pv is not None:
                return self.get_parser_detail(pv.log_format_id)
            raise ValueError(f"Parser '{parser_id}' not found")

        versions = [self._serialize_version(fmt, v) for v in fmt.versions]
        active_ver = next((v for v in versions if v["status"] == "active"), versions[0] if versions else None)
        discovery_runs = [
            {
                "id": dr.id,
                "llm_provider": dr.llm_provider,
                "llm_model": dr.llm_model,
                "attempt_number": dr.attempt_number,
                "duration_ms": dr.duration_ms,
                "prompt_tokens": dr.prompt_tokens,
                "completion_tokens": dr.completion_tokens,
                "total_tokens": dr.total_tokens,
                "validation_status": dr.validation_status,
                "validation_score": dr.validation_score,
                "error_summary": dr.error_summary,
                "created_at": dr.created_at,
            }
            for dr in sorted(fmt.discovery_runs, key=lambda r: r.created_at, reverse=True)
        ]
        return {
            "format_id": fmt.id,
            "format_name": fmt.name,
            "description": fmt.description,
            "format_signature": fmt.format_signature,
            "source_type": fmt.source_type,
            "active": fmt.active,
            "created_at": fmt.created_at,
            "updated_at": fmt.updated_at,
            "active_version": active_ver,
            "versions": versions,
            "discovery_runs": discovery_runs,
        }

    def list_versions(self, parser_id: str) -> List[Dict[str, Any]]:
        detail = self.get_parser_detail(parser_id)
        return detail["versions"]

    @staticmethod
    def _serialize_version(fmt: LogFormat, pv: ParserVersion) -> Dict[str, Any]:
        supported_fields: List[str] = []
        dynamic_fields: List[Dict[str, Any]] = []
        for pf in pv.parser_fields:
            sf = pf.schema_field
            if not sf:
                continue
            supported_fields.append(sf.field_name)
            if not sf.is_canonical:
                dynamic_fields.append(
                    {
                        "field_name": sf.field_name,
                        "data_type": sf.data_type,
                        "unit": sf.unit,
                        "category": sf.field_category,
                        "description": sf.description,
                        "extraction_rule": pf.extraction_rule,
                        "example_values": pf.example_values,
                        "reason": pf.reason,
                    }
                )
        return {
            "id": pv.id,
            "log_format_id": fmt.id,
            "format_name": fmt.name,
            "format_description": fmt.description,
            "version": pv.version,
            "parser_type": pv.parser_type,
            "parser_configuration": pv.parser_configuration,
            "field_mappings": pv.field_mappings,
            "pattern_fingerprint": pv.pattern_fingerprint,
            "validation_score": pv.validation_score,
            "validation_report": pv.validation_report,
            "generation_source": pv.generation_source,
            "llm_provider": pv.llm_provider,
            "llm_model": pv.llm_model,
            "status": pv.status,
            "reuse_count": pv.reuse_count,
            "created_at": pv.created_at,
            "supported_fields": sorted(supported_fields),
            "dynamic_fields": dynamic_fields,
        }
