"""Declarative parser configuration and LLM discovery response Pydantic contracts."""
import hashlib
import json
import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.constants import ALLOWED_TRANSFORMS

SNAKE_CASE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
FORBIDDEN_CODE_SNIPPETS = (
    "__import__",
    "eval(",
    "exec(",
    "subprocess",
    "os.system",
    "popen(",
    "drop table",
    "delete from",
    ";--",
)


def _check_no_code_payload(value: str | None) -> str | None:
    if value is None:
        return value
    lowered = value.lower()
    for token in FORBIDDEN_CODE_SNIPPETS:
        if token in lowered:
            raise ValueError(f"Disallowed code-like token '{token}' detected in parser config")
    return value


class DynamicFieldProposal(BaseModel):
    name: str
    data_type: Literal["string", "integer", "float", "boolean", "timestamp"]
    description: str = Field(min_length=3, max_length=500)
    unit: Optional[str] = Field(default=None, max_length=64)
    category: Literal["metric", "identifier", "categorical", "attribute"] = "attribute"
    source_field: str = Field(default="message", max_length=128)
    pattern: Optional[str] = Field(default=None, max_length=1500)
    json_path: Optional[str] = Field(default=None, max_length=256)
    example_values: List[Any] = Field(default_factory=list, max_length=10)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        norm = re.sub(r"[^a-z0-9_]+", "_", v.strip().lower()).strip("_")
        if not SNAKE_CASE_RE.match(norm):
            raise ValueError(f"Dynamic field name '{v}' must be snake_case (^[a-z][a-z0-9_]{{1,63}}$)")
        return norm

    @field_validator("pattern", "json_path", "description", "reason")
    @classmethod
    def validate_safe_strings(cls, v: Optional[str]) -> Optional[str]:
        return _check_no_code_payload(v)

    @model_validator(mode="after")
    def require_extraction_mechanism(self) -> "DynamicFieldProposal":
        if not self.pattern and not self.json_path:
            raise ValueError(
                f"Dynamic field '{self.name}' must specify either 'pattern' or 'json_path'"
            )
        return self


class SecondaryPatternRule(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    source_field: str = Field(default="message", max_length=128)
    pattern: str = Field(min_length=1, max_length=2000)
    target_field: str = Field(min_length=1, max_length=128)
    data_type: Literal["string", "integer", "float", "boolean", "timestamp"] = "string"
    transform: str = Field(default="none", max_length=64)
    unit: Optional[str] = Field(default=None, max_length=64)
    is_resource_id: bool = False

    @field_validator("pattern")
    @classmethod
    def validate_safe_pattern(cls, v: str) -> str:
        _check_no_code_payload(v)
        return v

    @field_validator("transform")
    @classmethod
    def validate_transform(cls, v: str) -> str:
        if v not in ALLOWED_TRANSFORMS:
            raise ValueError(f"Unsupported transform '{v}'. Allowed: {sorted(ALLOWED_TRANSFORMS)}")
        return v


class ParserConfig(BaseModel):
    format_name: str = Field(min_length=2, max_length=128)
    parser_type: Literal["regex", "json", "builtin"] = "regex"
    description: str = Field(min_length=3, max_length=1000)
    format_signatures: List[str] = Field(default_factory=list, max_length=20)
    header_pattern: Optional[str] = Field(default=None, max_length=3000)
    alternative_header_patterns: List[str] = Field(default_factory=list, max_length=10)
    json_required_keys: List[str] = Field(default_factory=list, max_length=20)
    builtin_handler: Optional[Literal["openstack", "hdfs", "bgl"]] = None
    required_fields: List[str] = Field(default_factory=lambda: ["message"])
    optional_fields: List[str] = Field(default_factory=list)
    field_mappings: Dict[str, str] = Field(default_factory=dict)
    timestamp_formats: List[str] = Field(default_factory=list, max_length=20)
    timestamp_field: str = Field(default="timestamp", max_length=128)
    timestamp_utc_field: Optional[str] = Field(default=None, max_length=128)
    epoch_field: Optional[str] = Field(default=None, max_length=128)
    severity_mapping: Dict[str, str] = Field(default_factory=dict)
    field_transforms: Dict[str, str] = Field(default_factory=dict)
    secondary_patterns: List[SecondaryPatternRule] = Field(default_factory=list, max_length=30)
    new_fields: List[DynamicFieldProposal] = Field(default_factory=list, max_length=25)
    multiline_strategy: Literal[
        "single_line",
        "indent_or_traceback",
        "timestamp_anchored",
        "regex_continuation",
    ] = "single_line"
    continuation_pattern: Optional[str] = Field(default=None, max_length=500)
    example_expected_extractions: List[Dict[str, Any]] = Field(default_factory=list, max_length=10)

    @field_validator("format_name")
    @classmethod
    def normalize_format_name(cls, v: str) -> str:
        norm = re.sub(r"[^a-z0-9_]+", "_", v.strip().lower()).strip("_")
        if not SNAKE_CASE_RE.match(norm):
            raise ValueError(f"format_name '{v}' must normalize to snake_case")
        return norm

    @field_validator("header_pattern", "continuation_pattern", "description")
    @classmethod
    def validate_no_code(cls, v: Optional[str]) -> Optional[str]:
        return _check_no_code_payload(v)

    @field_validator("alternative_header_patterns")
    @classmethod
    def validate_alt_patterns(cls, patterns: List[str]) -> List[str]:
        for p in patterns:
            _check_no_code_payload(p)
        return patterns

    @field_validator("field_transforms")
    @classmethod
    def validate_field_transforms(cls, transforms: Dict[str, str]) -> Dict[str, str]:
        for k, v in transforms.items():
            if v not in ALLOWED_TRANSFORMS:
                raise ValueError(f"Transform '{v}' for '{k}' is not in ALLOWED_TRANSFORMS")
        return transforms

    @model_validator(mode="after")
    def validate_parser_requirements(self) -> "ParserConfig":
        if self.parser_type in ("regex", "builtin") and not self.header_pattern:
            raise ValueError(f"parser_type='{self.parser_type}' requires header_pattern")
        if self.parser_type == "json" and not self.field_mappings:
            raise ValueError("parser_type='json' requires field_mappings")
        if self.multiline_strategy == "regex_continuation" and not self.continuation_pattern:
            raise ValueError("multiline_strategy='regex_continuation' requires continuation_pattern")
        return self

    def compute_fingerprint(self) -> str:
        """Deterministic SHA-256 fingerprint of core parsing logic for duplicate pattern detection."""
        canonical_payload = {
            "parser_type": self.parser_type,
            "builtin_handler": self.builtin_handler,
            "header_pattern": (self.header_pattern or "").strip(),
            "alternative_header_patterns": sorted(p.strip() for p in self.alternative_header_patterns),
            "json_required_keys": sorted(self.json_required_keys),
            "field_mappings": dict(sorted(self.field_mappings.items())),
            "secondary_patterns": sorted(
                (
                    r.source_field,
                    r.pattern.strip(),
                    r.target_field,
                    r.data_type,
                    r.transform,
                )
                for r in self.secondary_patterns
            ),
            "new_fields": sorted(
                (f.name, f.data_type, f.source_field, (f.pattern or "").strip(), (f.json_path or "").strip())
                for f in self.new_fields
            ),
        }
        encoded = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class ValidationFailedExample(BaseModel):
    line_number: int
    raw_log: str
    reason: str


class ValidationReport(BaseModel):
    tested_sample_count: int
    passed_sample_count: int
    validation_score: float
    accepted: bool
    threshold: float
    required_field_coverage: Dict[str, float] = Field(default_factory=dict)
    timestamp_valid_rate: float = 0.0
    dynamic_field_coverage: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    rejected_dynamic_fields: List[Dict[str, str]] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    failed_examples: List[ValidationFailedExample] = Field(default_factory=list)
