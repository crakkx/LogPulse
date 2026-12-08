"""FastAPI request and response schemas."""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class UploadResponse(BaseModel):
    id: str
    original_filename: str
    stored_path: str
    file_size: int
    file_hash: str
    detected_format: Optional[str] = None
    uploaded_at: datetime
    duplicate_of_file_id: Optional[str] = None
    job_id: Optional[str] = None


class ProcessJobRequest(BaseModel):
    run_id: Optional[str] = Field(default=None, max_length=128)
    parser_version_id: Optional[str] = Field(default=None, max_length=36)
    force_rediscover: bool = False


class JobParserSummary(BaseModel):
    parser_version_id: str
    format_name: str
    version: int
    generation_source: str
    role: str
    matched_records: int


class ProcessingJobResponse(BaseModel):
    id: str
    uploaded_file_id: str
    original_filename: Optional[str] = None
    file_size: Optional[int] = None
    parser_version_id: Optional[str] = None
    format_name: Optional[str] = None
    parser_version: Optional[int] = None
    generation_source: Optional[str] = None
    run_id: str
    status: str
    current_stage: str
    progress: float
    total_records: int
    parsed_records: int
    rejected_records: int
    parsing_success_rate: Optional[float] = None
    llm_invocation_count: int
    parser_reused: bool
    format_drift_detected: bool
    output_csv_path: Optional[str] = None
    rejection_file_path: Optional[str] = None
    exploration_report_path: Optional[str] = None
    exploration_md_path: Optional[str] = None
    profile_json_path: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    duration_seconds: Optional[float] = None
    parsers_used: List[JobParserSummary] = Field(default_factory=list)


class PaginatedUploadsResponse(BaseModel):
    items: List[UploadResponse]
    total: int
    page: int
    page_size: int


class PaginatedJobsResponse(BaseModel):
    items: List[ProcessingJobResponse]
    total: int
    page: int
    page_size: int


class SchemaFieldResponse(BaseModel):
    id: str
    field_name: str
    data_type: str
    description: str
    unit: Optional[str] = None
    field_category: str
    is_canonical: bool
    nullable: bool
    created_at: datetime
    associated_formats: List[str] = Field(default_factory=list)
    extraction_rules: List[Dict[str, Any]] = Field(default_factory=list)


class ParserVersionSummary(BaseModel):
    id: str
    log_format_id: str
    format_name: str
    format_description: str
    version: int
    parser_type: str
    parser_configuration: Dict[str, Any]
    field_mappings: Dict[str, Any]
    pattern_fingerprint: str
    validation_score: float
    validation_report: Dict[str, Any]
    generation_source: str
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None
    status: str
    reuse_count: int
    created_at: datetime
    supported_fields: List[str] = Field(default_factory=list)
    dynamic_fields: List[Dict[str, Any]] = Field(default_factory=list)


class ParserDetailResponse(BaseModel):
    format_id: str
    format_name: str
    description: str
    format_signature: str
    source_type: str
    active: bool
    created_at: datetime
    updated_at: datetime
    active_version: Optional[ParserVersionSummary] = None
    versions: List[ParserVersionSummary] = Field(default_factory=list)
    discovery_runs: List[Dict[str, Any]] = Field(default_factory=list)


class SandboxValidateRequest(BaseModel):
    sample_lines: List[str] = Field(min_length=1, max_length=200)
    version_id: Optional[str] = None


class SandboxValidateResponse(BaseModel):
    parser_version_id: str
    format_name: str
    version: int
    validation_report: Dict[str, Any]
    extracted_preview: List[Dict[str, Any]]


class OverviewStatsResponse(BaseModel):
    total_uploaded_files: int
    total_processed_logs: int
    active_parser_configurations: int
    llm_generated_parsers: int
    recognized_log_formats: int
    average_parsing_coverage: float
    total_dynamic_fields: int
    recent_jobs: List[ProcessingJobResponse]
    parser_reuse_stats: List[Dict[str, Any]]
