"""Parser validation engine: safety checks, held-out extraction verification, and scoring."""
import re as std_re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import get_settings
from app.core.constants import CANONICAL_FIELD_SET, CANONICAL_SYNONYMS
from app.parsers.generic import CompiledParser, RecordParseError, iter_logical_records
from app.parsers.safe_regex import RegexExecutionTimeoutError, UnsafeRegexError
from app.schemas.parser_config import (
    DynamicFieldProposal,
    ParserConfig,
    ValidationFailedExample,
    ValidationReport,
)


def check_dynamic_field_semantics(
    proposal: DynamicFieldProposal,
    seen_names: set[str],
) -> Optional[str]:
    """Return error reason if a proposed dynamic field duplicates canonical schema or names."""
    name = proposal.name
    if name in CANONICAL_FIELD_SET:
        return f"Dynamic field '{name}' conflicts with existing canonical field '{name}'"
    if name in CANONICAL_SYNONYMS:
        canonical_target = CANONICAL_SYNONYMS[name]
        return (
            f"Dynamic field '{name}' is semantically redundant with canonical field '{canonical_target}'; "
            f"map to '{canonical_target}' instead"
        )
    if name in seen_names:
        return f"Duplicate dynamic field proposal '{name}'"
    seen_names.add(name)
    return None


class ParserValidator:
    """Validates parser configs deterministically against held-out sample records."""

    def __init__(self, threshold: Optional[float] = None):
        self.settings = get_settings()
        self.threshold = threshold if threshold is not None else self.settings.parser_validation_threshold

    def validate(
        self,
        config: ParserConfig,
        sample_lines: List[str],
        check_dynamic_presence: bool = True,
    ) -> Tuple[ValidationReport, Optional[CompiledParser]]:
        errors: List[str] = []
        warnings: List[str] = []
        failed_examples: List[ValidationFailedExample] = []

        # 1. Compile and check regex/schema safety
        try:
            compiled = CompiledParser(config)
        except (UnsafeRegexError, ValueError) as exc:
            errors.append(f"Configuration compilation failed: {exc}")
            return (
                ValidationReport(
                    tested_sample_count=len(sample_lines),
                    passed_sample_count=0,
                    validation_score=0.0,
                    accepted=False,
                    threshold=self.threshold,
                    errors=errors,
                ),
                None,
            )

        # 2. Check capture group mappings for regex parsers
        if config.parser_type == "regex" and compiled.header_regexes:
            all_groups = set()
            for pat in compiled.header_regexes:
                all_groups.update(pat.groupindex.keys())
            for _, sec_pat in compiled.secondary_compiled:
                all_groups.update(sec_pat.groupindex.keys())
            for src_key in config.field_mappings:
                if src_key not in all_groups:
                    warnings.append(
                        f"Mapped field '{src_key}' does not appear as a named group in regexes"
                    )
            if not all_groups:
                errors.append("Header regex must define named capture groups (?P<field>...)")

        # 3. Validate dynamic field naming & canonical duplicate semantics
        seen_dyn_names: set[str] = set()
        rejected_dynamic_fields: List[Dict[str, str]] = []
        for dyn in config.new_fields:
            sem_err = check_dynamic_field_semantics(dyn, seen_dyn_names)
            if sem_err:
                rejected_dynamic_fields.append({"name": dyn.name, "reason": sem_err})
                errors.append(sem_err)

        if errors:
            return (
                ValidationReport(
                    tested_sample_count=len(sample_lines),
                    passed_sample_count=0,
                    validation_score=0.0,
                    accepted=False,
                    threshold=self.threshold,
                    rejected_dynamic_fields=rejected_dynamic_fields,
                    errors=errors,
                    warnings=warnings,
                ),
                None,
            )

        # 4. Assemble multiline logical records if configured
        clean_samples = [s.rstrip("\r\n") for s in sample_lines if s and s.strip()]
        if not clean_samples:
            errors.append("No non-empty sample lines provided for validation")
            return (
                ValidationReport(
                    tested_sample_count=0,
                    passed_sample_count=0,
                    validation_score=0.0,
                    accepted=False,
                    threshold=self.threshold,
                    errors=errors,
                ),
                compiled,
            )

        logical_records = list(iter_logical_records(clean_samples, [compiled]))
        tested_count = len(logical_records)
        passed_count = 0
        timestamp_valid_count = 0
        timestamp_present_count = 0
        req_field_hits: Dict[str, int] = {f: 0 for f in config.required_fields}
        dyn_hits: Dict[str, int] = {d.name: 0 for d in config.new_fields}
        dyn_examples: Dict[str, List[Any]] = {d.name: [] for d in config.new_fields}

        for line_no, raw_rec in logical_records:
            try:
                row = compiled.parse_record(
                    raw_rec,
                    run_id="validation",
                    source_file="sample.log",
                    line_number=line_no,
                    strict_types=True,
                )
            except (RecordParseError, RegexExecutionTimeoutError, ValueError, OverflowError) as exc:
                if len(failed_examples) < 10:
                    failed_examples.append(
                        ValidationFailedExample(
                            line_number=line_no,
                            raw_log=raw_rec[:500],
                            reason=str(exc),
                        )
                    )
                continue

            # Check required fields extracted & non-empty
            rec_failures: List[str] = []
            for req in config.required_fields:
                mapped_req = config.field_mappings.get(req, req)
                val = row.get(mapped_req)
                if val is None or (isinstance(val, str) and not val.strip()):
                    # For built-ins like date/time merged into timestamp:
                    if req in ("date", "time") and row.get("timestamp"):
                        req_field_hits[req] += 1
                        continue
                    rec_failures.append(f"Missing required field '{req}'")
                else:
                    req_field_hits[req] += 1

            # Validate timestamp format if present or required
            ts_required = any(r in ("timestamp", "date", "time") for r in config.required_fields)
            if row.get("timestamp"):
                timestamp_present_count += 1
                try:
                    datetime.fromisoformat(str(row["timestamp"]))
                    timestamp_valid_count += 1
                except ValueError:
                    rec_failures.append(f"Invalid ISO timestamp '{row['timestamp']}'")
            elif ts_required:
                rec_failures.append("Timestamp failed to parse with configured timestamp_formats")

            # Consistency check: prevent regex dumping entire raw log into message without extracting structure
            if config.parser_type == "regex" and row.get("message") == raw_rec:
                has_metadata = any(
                    row.get(k) not in (None, "", "UNKNOWN")
                    for k in ("timestamp", "level_raw", "service", "component", "host", "http_method")
                )
                if not has_metadata:
                    rec_failures.append(
                        "Overly broad regex captured full raw log as message with no structured metadata"
                    )

            # Consistency check: ensure extracted level_raw / component appear in raw_log
            if config.parser_type == "regex":
                for check_col in ("level_raw", "component", "host"):
                    cval = row.get(check_col)
                    if cval and str(cval) not in raw_rec:
                        rec_failures.append(
                            f"Extracted {check_col}='{cval}' does not match content in raw log"
                        )

            if rec_failures:
                if len(failed_examples) < 10:
                    failed_examples.append(
                        ValidationFailedExample(
                            line_number=line_no,
                            raw_log=raw_rec[:500],
                            reason="; ".join(rec_failures),
                        )
                    )
                continue

            passed_count += 1
            import json

            attrs = json.loads(row["attributes"])
            for d in config.new_fields:
                if d.name in attrs and attrs[d.name] is not None:
                    dyn_hits[d.name] += 1
                    if len(dyn_examples[d.name]) < 5:
                        dyn_examples[d.name].append(attrs[d.name])

        # Verify dynamic fields actually appear in sampled logs
        dynamic_field_coverage: Dict[str, Dict[str, Any]] = {}
        if check_dynamic_presence and config.new_fields and passed_count > 0:
            for d in config.new_fields:
                hits = dyn_hits[d.name]
                dynamic_field_coverage[d.name] = {
                    "matched_count": hits,
                    "coverage_rate": round(hits / passed_count, 4),
                    "examples": dyn_examples[d.name],
                }
                if hits == 0:
                    rejected_dynamic_fields.append(
                        {
                            "name": d.name,
                            "reason": f"Dynamic field '{d.name}' matched 0 records in validation sample",
                        }
                    )
                    warnings.append(
                        f"Proposed dynamic field '{d.name}' matched 0 records in held-out sample"
                    )

        score = round(passed_count / tested_count, 4) if tested_count else 0.0
        ts_rate = (
            round(timestamp_valid_count / timestamp_present_count, 4)
            if timestamp_present_count
            else 0.0
        )
        req_coverage = {
            f: round(req_field_hits[f] / tested_count, 4) if tested_count else 0.0
            for f in config.required_fields
        }

        accepted = (score >= self.threshold) and (len(errors) == 0)
        if not accepted and not errors:
            errors.append(
                f"Validation score {score:.2%} is below acceptance threshold {self.threshold:.2%}"
            )

        return (
            ValidationReport(
                tested_sample_count=tested_count,
                passed_sample_count=passed_count,
                validation_score=score,
                accepted=accepted,
                threshold=self.threshold,
                required_field_coverage=req_coverage,
                timestamp_valid_rate=ts_rate,
                dynamic_field_coverage=dynamic_field_coverage,
                rejected_dynamic_fields=rejected_dynamic_fields,
                errors=errors,
                warnings=warnings,
                failed_examples=failed_examples,
            ),
            compiled,
        )
