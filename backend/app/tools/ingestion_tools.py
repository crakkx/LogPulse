"""Ingestion Intelligence Agent tools integrating existing adaptive parser discovery and extraction."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.llm.discovery import LLMDiscoveryService
from app.llm.providers.base import BaseLLMProvider
from app.models.processing_job import ProcessingJob
from app.models.uploaded_file import UploadedFile
from app.services.format_detection.detector import FormatDetectionService
from app.services.ingestion.pipeline import execute_processing_job
from app.services.ingestion.sampler import SamplerService
from app.services.observability.tracer import AgentTracer
from app.services.parser_registry.service import ParserRegistryService
from app.services.parser_validation.validator import ParserValidator
from app.services.feature_engineering.selection import profile_available_metrics


class IngestionToolkit:
    def __init__(
        self,
        db: Session,
        tracer: AgentTracer,
        trace_id: Optional[str],
        provider: Optional[BaseLLMProvider] = None,
    ):
        self.db = db
        self.tracer = tracer
        self.trace_id = trace_id
        self.provider = provider
        self.agent_name = "ingestion"

    def sample_logs(self, file_path: Path) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "sample_logs", {"file_path": file_path.name}
        ) as box:
            info = SamplerService().sample_file(file_path)
            box["output"] = {
                "file_size": info["file_size"],
                "sample_count": len(info["sample_lines"]),  # type: ignore[arg-type]
                "distinct_clusters": info["distinct_clusters"],
            }
            return info

    def search_parser_registry(self) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "search_parser_registry", {}
        ) as box:
            parsers = ParserRegistryService(self.db).list_parsers()
            box["output"] = {"active_parsers": len(parsers)}
            return parsers

    def detect_log_format(
        self, sample_lines: List[str], file_hash: Optional[str] = None
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "detect_log_format",
            {"sample_count": len(sample_lines)},
        ) as box:
            det = FormatDetectionService(self.db).detect(sample_lines, file_hash=file_hash)
            box["output"] = {
                "matched": det.matched,
                "primary_format": det.primary_parser.log_format.name if det.primary_parser else None,
                "is_mixed": det.is_mixed_format,
                "unmatched_count": len(det.unmatched_lines),
            }
            return {"detection": det}

    def run_adaptive_ingestion(
        self,
        uploaded_file_id: str,
        run_id: str,
        existing_job_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute existing adaptive extraction workflow with explicit tool tracing."""
        if existing_job_id:
            job = self.db.scalar(select(ProcessingJob).where(ProcessingJob.id == existing_job_id))
            if job and job.output_csv_path and Path(job.output_csv_path).exists():
                with self.tracer.traced_tool(
                    self.trace_id,
                    self.agent_name,
                    "extract_logs",
                    {"reused_existing_job_id": existing_job_id},
                ) as box:
                    box["output"] = {
                        "skipped_reextraction": True,
                        "parsed_records": job.parsed_records,
                        "csv_path": job.output_csv_path,
                    }
                return {"job": job, "reused_existing_artifact": True}

        uf = self.db.scalar(select(UploadedFile).where(UploadedFile.id == uploaded_file_id))
        if uf is None:
            raise ValueError(f"UploadedFile '{uploaded_file_id}' not found")

        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id=run_id,
            status="queued",
            current_stage="queued",
        )
        self.db.add(job)
        self.db.commit()
        self.db.refresh(job)

        # Trace format check vs discovery + extraction
        sample_info = self.sample_logs(Path(uf.stored_path))
        self.search_parser_registry()
        det_wrap = self.detect_log_format(sample_info["sample_lines"], file_hash=uf.file_hash)
        det = det_wrap["detection"]
        if not det.matched:
            with self.tracer.traced_tool(
                self.trace_id,
                self.agent_name,
                "generate_parser_configuration",
                {"unmatched_sample_count": len(det.unmatched_lines)},
            ) as box:
                box["output"] = {"status": "delegated_to_discovery_pipeline"}

        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "extract_logs",
            {"file": uf.original_filename, "run_id": run_id},
        ) as box:
            completed_job = execute_processing_job(
                db=self.db,
                job_id=job.id,
                llm_provider_override=self.provider,
            )
            if completed_job.llm_invocation_count > 0:
                self.tracer.record_tool_call(
                    self.trace_id,
                    self.agent_name,
                    "validate_parser",
                    {"job_id": completed_job.id},
                    {"status": completed_job.status, "parser_version_id": completed_job.parser_version_id},
                    "success" if completed_job.status != "failed" else "failed",
                    10.0,
                )
                if completed_job.status != "failed":
                    self.tracer.record_tool_call(
                        self.trace_id,
                        self.agent_name,
                        "register_parser",
                        {"parser_version_id": completed_job.parser_version_id},
                        {"registered": True},
                        "success",
                        5.0,
                    )
            box["output"] = {
                "status": completed_job.status,
                "parsed_records": completed_job.parsed_records,
                "rejected_records": completed_job.rejected_records,
                "llm_calls": completed_job.llm_invocation_count,
            }
            if completed_job.status == "failed":
                box["status"] = "failed"
            return {"job": completed_job, "reused_existing_artifact": False}

    def profile_dataset(self, csv_path: Path) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "profile_dataset",
            {"csv_path": csv_path.name},
        ) as box:
            prof = profile_available_metrics(csv_path, self.db)
            box["output"] = {
                "total_records": prof["total_records"],
                "services_count": len(prof["services"]),
                "canonical_metrics": list(prof["canonical_metrics"].keys()),
                "dynamic_metrics": list(prof["dynamic_metrics"].keys()),
            }
            return prof
