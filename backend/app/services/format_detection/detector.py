"""Automatic log format detection engine supporting single and mixed-format logs."""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.models.log_format import LogFormat
from app.models.parser_version import ParserVersion
from app.models.uploaded_file import UploadedFile
from app.parsers.generic import CompiledParser, RecordParseError
from app.parsers.safe_regex import RegexExecutionTimeoutError
from app.schemas.parser_config import ParserConfig, ValidationReport
from app.services.parser_validation.validator import ParserValidator


@dataclass
class DetectionResult:
    matched: bool
    primary_parser: Optional[ParserVersion] = None
    variant_parsers: List[ParserVersion] = field(default_factory=list)
    validation_report: Optional[ValidationReport] = None
    unmatched_lines: List[str] = field(default_factory=list)
    candidate_scores: List[Dict[str, object]] = field(default_factory=list)
    is_mixed_format: bool = False


class FormatDetectionService:
    """Evaluates registered active parsers against sampled records before falling back to LLM."""

    def __init__(self, db: Session, threshold: Optional[float] = None):
        self.db = db
        settings = get_settings()
        self.threshold = threshold if threshold is not None else settings.parser_validation_threshold
        self.validator = ParserValidator(threshold=self.threshold)

    def _load_active_candidates(self, file_hash: Optional[str] = None) -> List[ParserVersion]:
        """Load active parser versions, prioritizing any parser previously linked to identical file_hash."""
        stmt = (
            select(ParserVersion)
            .join(LogFormat)
            .options(selectinload(ParserVersion.log_format))
            .where(ParserVersion.status == "active", LogFormat.active.is_(True))
            .order_by(ParserVersion.reuse_count.desc(), ParserVersion.created_at.asc())
        )
        candidates = list(self.db.scalars(stmt).all())

        # Prioritize built-ins in deterministic specificity order, plus previously matched file_hash parser
        priority_ids: List[str] = []
        if file_hash:
            prev_file = self.db.scalar(
                select(UploadedFile)
                .where(UploadedFile.file_hash == file_hash, UploadedFile.detected_format.is_not(None))
                .order_by(UploadedFile.uploaded_at.desc())
            )
            if prev_file and prev_file.detected_format:
                for c in candidates:
                    if c.log_format.name == prev_file.detected_format:
                        priority_ids.append(c.id)

        def sort_key(pv: ParserVersion) -> Tuple[int, int, str]:
            is_hash_hint = 0 if pv.id in priority_ids else 1
            # Test built-in structured formats (openstack/bgl/hdfs/etc.) and validated LLM parsers
            source_rank = 0 if pv.generation_source == "builtin" else 1
            return (is_hash_hint, source_rank, pv.log_format.name)

        return sorted(candidates, key=sort_key)

    def detect(
        self,
        sample_lines: List[str],
        file_hash: Optional[str] = None,
        manual_parser_version_id: Optional[str] = None,
    ) -> DetectionResult:
        """Detect known parser(s) from registered DB configurations using content validation."""
        if manual_parser_version_id:
            pv = self.db.scalar(
                select(ParserVersion)
                .options(selectinload(ParserVersion.log_format))
                .where(ParserVersion.id == manual_parser_version_id)
            )
            if not pv:
                raise ValueError(f"Manual parser_version_id '{manual_parser_version_id}' not found")
            cfg = ParserConfig.model_validate(pv.parser_configuration)
            report, _ = self.validator.validate(cfg, sample_lines, check_dynamic_presence=False)
            return DetectionResult(
                matched=True,
                primary_parser=pv,
                validation_report=report,
                candidate_scores=[
                    {
                        "parser_version_id": pv.id,
                        "format_name": pv.log_format.name,
                        "score": report.validation_score,
                        "manual_override": True,
                    }
                ],
            )

        candidates = self._load_active_candidates(file_hash=file_hash)
        if not candidates or not sample_lines:
            return DetectionResult(matched=False, unmatched_lines=sample_lines)

        evaluated: List[Tuple[ParserVersion, ValidationReport, CompiledParser]] = []
        candidate_scores: List[Dict[str, object]] = []

        for pv in candidates:
            try:
                cfg = ParserConfig.model_validate(pv.parser_configuration)
                report, compiled = self.validator.validate(
                    cfg, sample_lines, check_dynamic_presence=False
                )
            except Exception:
                continue
            if compiled is None:
                continue
            candidate_scores.append(
                {
                    "parser_version_id": pv.id,
                    "format_name": pv.log_format.name,
                    "version": pv.version,
                    "score": report.validation_score,
                    "accepted": report.accepted,
                }
            )
            evaluated.append((pv, report, compiled))

        # 1. Single-parser best match
        accepted_singles = [item for item in evaluated if item[1].accepted]
        if accepted_singles:
            best_pv, best_report, _ = max(
                accepted_singles,
                key=lambda x: (x[1].validation_score, x[0].generation_source == "llm", x[0].reuse_count),
            )
            return DetectionResult(
                matched=True,
                primary_parser=best_pv,
                validation_report=best_report,
                candidate_scores=candidate_scores,
            )

        # 2. Check mixed-format coverage across multiple active registered parsers
        clean_lines = [s.rstrip("\r\n") for s in sample_lines if s and s.strip()]
        remaining = list(clean_lines)
        selected_parsers: List[Tuple[ParserVersion, int]] = []
        for pv, _, compiled in sorted(
            evaluated, key=lambda x: x[1].validation_score, reverse=True
        ):
            if not remaining:
                break
            next_remaining: List[str] = []
            matched_here = 0
            for ln in remaining:
                try:
                    compiled.parse_record(ln, "detect", "sample.log", 1, strict_types=True)
                    matched_here += 1
                except (RecordParseError, RegexExecutionTimeoutError, ValueError, OverflowError):
                    next_remaining.append(ln)
            if matched_here >= max(2, int(len(clean_lines) * 0.1)):
                selected_parsers.append((pv, matched_here))
                remaining = next_remaining

        covered = len(clean_lines) - len(remaining)
        combined_rate = (covered / len(clean_lines)) if clean_lines else 0.0
        if selected_parsers and combined_rate >= self.threshold:
            primary_pv = selected_parsers[0][0]
            variant_pvs = [pv for pv, _ in selected_parsers[1:]]
            return DetectionResult(
                matched=True,
                primary_parser=primary_pv,
                variant_parsers=variant_pvs,
                validation_report=ValidationReport(
                    tested_sample_count=len(clean_lines),
                    passed_sample_count=covered,
                    validation_score=round(combined_rate, 4),
                    accepted=True,
                    threshold=self.threshold,
                    warnings=[
                        f"Mixed-format file matched {len(selected_parsers)} registered parsers"
                    ],
                ),
                candidate_scores=candidate_scores,
                is_mixed_format=len(selected_parsers) > 1,
            )

        # 3. No full match; return remaining unmatched lines so LLM discovery targets the unseen format
        unmatched = remaining if selected_parsers else clean_lines
        return DetectionResult(
            matched=False,
            variant_parsers=[pv for pv, _ in selected_parsers],
            unmatched_lines=unmatched,
            candidate_scores=candidate_scores,
            is_mixed_format=bool(selected_parsers),
        )
