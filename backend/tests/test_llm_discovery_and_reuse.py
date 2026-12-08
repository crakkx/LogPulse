"""Tests for LLM discovery fallback, dynamic field discovery, validation retries, and duplicate pattern prevention."""
import csv
import json
from pathlib import Path

from sqlalchemy import func, select

from app.llm.providers.base import BaseLLMProvider, LLMCompletionResult
from app.models.log_format import LogFormat
from app.models.parser_version import ParserVersion
from app.models.processing_job import ProcessingJob
from app.models.schema_field import SchemaField
from app.schemas.parser_config import ParserConfig, ValidationReport
from app.services.ingestion.pipeline import execute_processing_job
from app.services.parser_registry.service import ParserRegistryService

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


VALID_CUSTOM_APP_CONFIG = {
    "format_name": "custom_order_service_log",
    "parser_type": "regex",
    "description": "Custom microservice timestamped logs with trace_id, retry_count, and queue_depth",
    "format_signatures": ["trace_id=", "retry_count=", "queue_depth="],
    "header_pattern": r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\s+\[(?P<level>[A-Z]+)\]\s+(?P<service>\S+)\s+(?P<message>.*)$",
    "alternative_header_patterns": [],
    "required_fields": ["timestamp", "level", "service", "message"],
    "optional_fields": [],
    "field_mappings": {
        "timestamp": "timestamp",
        "level": "level",
        "service": "service",
        "message": "message",
    },
    "timestamp_formats": ["ISO8601"],
    "severity_mapping": {"WARN": "WARNING"},
    "field_transforms": {},
    "secondary_patterns": [],
    "new_fields": [
        {
            "name": "trace_id",
            "data_type": "string",
            "description": "Distributed trace identifier",
            "unit": None,
            "category": "identifier",
            "source_field": "message",
            "pattern": r"trace_id=(?P<trace_id>\S+)",
            "example_values": ["tr-901a"],
            "reason": "Cross-service trace correlation ID distinct from single-hop request_id",
        },
        {
            "name": "retry_count",
            "data_type": "integer",
            "description": "Number of operation retries",
            "unit": "count",
            "category": "metric",
            "source_field": "message",
            "pattern": r"retry_count=(?P<retry_count>\d+)",
            "example_values": [0, 3],
            "reason": "Tracks retry amplification across services",
        },
        {
            "name": "queue_depth",
            "data_type": "integer",
            "description": "Pending queue depth at event time",
            "unit": "items",
            "category": "metric",
            "source_field": "message",
            "pattern": r"queue_depth=(?P<queue_depth>\d+)",
            "example_values": [12, 47],
            "reason": "Tracks worker backlog saturation",
        },
    ],
    "multiline_strategy": "single_line",
}


class CountingMockLLMProvider(BaseLLMProvider):
    provider_name = "mock"
    model_name = "mock-mistral-large"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.last_messages = None

    def generate_json(self, messages):
        self.calls += 1
        self.last_messages = messages
        payload = self.responses[min(self.calls - 1, len(self.responses) - 1)]
        return LLMCompletionResult(
            parsed_json=payload,
            raw_text=json.dumps(payload),
            provider=self.provider_name,
            model=self.model_name,
            duration_ms=42.5,
            prompt_tokens=320,
            completion_tokens=180,
            total_tokens=500,
        )


def test_llm_discovery_dynamic_fields_and_reuse_no_duplicates(client, test_env, monkeypatch):
    mock_llm = CountingMockLLMProvider([VALID_CUSTOM_APP_CONFIG])
    monkeypatch.setattr("app.llm.discovery.get_llm_provider", lambda: mock_llm)

    sample_file = FIXTURES_DIR / "custom_app_sample.log"
    second_file = FIXTURES_DIR / "custom_app_second.log"

    # 1. First upload triggers LLM discovery -> validates -> registers dynamic fields -> extracts
    with sample_file.open("rb") as f:
        up1 = client.post("/api/v1/uploads", files={"file": ("custom_app_sample.log", f, "text/plain")})
    assert up1.status_code == 201
    file1_id = up1.json()["id"]

    proc1 = client.post(f"/api/v1/uploads/{file1_id}/process", json={"run_id": "custom_run_1"})
    assert proc1.status_code == 202
    job1_id = proc1.json()["id"]

    job1 = client.get(f"/api/v1/jobs/{job1_id}").json()
    assert job1["status"] == "completed"
    assert job1["parsed_records"] == 12
    assert job1["rejected_records"] == 0
    assert job1["llm_invocation_count"] == 1
    assert job1["parser_reused"] is False
    assert job1["format_name"] == "custom_order_service_log"
    assert mock_llm.calls == 1

    # Verify prompt injection defense wrapped samples properly
    assert any("<UNTRUSTED_LOG_SAMPLES>" in m["content"] for m in mock_llm.last_messages)

    # Verify dynamic fields registered & extracted
    dyn_fields = client.get("/api/v1/schema/dynamic-fields").json()
    dyn_names = {d["field_name"] for d in dyn_fields}
    assert {"trace_id", "retry_count", "queue_depth"}.issubset(dyn_names)

    # Verify Canonical CSV (28 columns) vs Extended CSV (28 + flattened dynamic attributes)
    canon_resp = client.get(f"/api/v1/jobs/{job1_id}/download?mode=canonical")
    assert canon_resp.status_code == 200
    canon_rows = list(csv.DictReader(canon_resp.text.splitlines()))
    assert len(canon_rows) == 12
    assert len(canon_rows[0]) == 28
    attrs0 = json.loads(canon_rows[2]["attributes"])
    assert attrs0["trace_id"] == "tr-901c"
    assert attrs0["retry_count"] == 3
    assert attrs0["queue_depth"] == 47

    ext_resp = client.get(f"/api/v1/jobs/{job1_id}/download?mode=extended")
    assert ext_resp.status_code == 200
    ext_rows = list(csv.DictReader(ext_resp.text.splitlines()))
    assert "retry_count" in ext_rows[0]
    assert "queue_depth" in ext_rows[0]
    assert "trace_id" in ext_rows[0]
    assert ext_rows[2]["retry_count"] == "3"

    # Verify exploration metrics include discovered dynamic metrics
    exp = client.get(f"/api/v1/results/{job1_id}/exploration").json()
    metrics = exp["groups"][0]["metrics"]
    assert "retry_count" in metrics and metrics["retry_count"]["is_dynamic"] is True
    assert metrics["retry_count"]["max"] == 5.0
    assert "queue_depth" in metrics and metrics["queue_depth"]["max"] == 88.0

    # 2. Upload the EXACT SAME log file twice -> MUST reuse existing parser, 0 LLM calls, NO duplicate regex!
    with sample_file.open("rb") as f:
        up_dup = client.post("/api/v1/uploads", files={"file": ("custom_app_sample_copy.log", f, "text/plain")})
    assert up_dup.status_code == 201
    assert up_dup.json()["duplicate_of_file_id"] == file1_id

    proc_dup = client.post(f"/api/v1/uploads/{up_dup.json()['id']}/process")
    assert proc_dup.status_code == 202
    job_dup = client.get(f"/api/v1/jobs/{proc_dup.json()['id']}").json()
    assert job_dup["status"] == "completed"
    assert job_dup["parser_reused"] is True
    assert job_dup["llm_invocation_count"] == 0
    assert mock_llm.calls == 1  # ZERO additional LLM calls

    # 3. Upload a DIFFERENT file with the same format -> MUST also reuse parser, 0 LLM calls!
    with second_file.open("rb") as f:
        up2 = client.post("/api/v1/uploads", files={"file": ("custom_app_second.log", f, "text/plain")})
    assert up2.status_code == 201
    proc2 = client.post(f"/api/v1/uploads/{up2.json()['id']}/process")
    job2 = client.get(f"/api/v1/jobs/{proc2.json()['id']}").json()
    assert job2["status"] == "completed"
    assert job2["parsed_records"] == 6
    assert job2["parser_reused"] is True
    assert job2["llm_invocation_count"] == 0
    assert mock_llm.calls == 1

    # Verify ONLY ONE LogFormat and ONE ParserVersion were created for custom_order_service_log
    with test_env["session_factory"]() as db:
        fmt = db.scalar(select(LogFormat).where(LogFormat.name == "custom_order_service_log"))
        assert fmt is not None
        ver_count = db.scalar(
            select(func.count(ParserVersion.id)).where(ParserVersion.log_format_id == fmt.id)
        )
        assert ver_count == 1
        pv = db.scalar(select(ParserVersion).where(ParserVersion.log_format_id == fmt.id))
        assert pv.reuse_count == 2


def test_parser_registry_fingerprint_deduplication(test_env):
    with test_env["session_factory"]() as db:
        reg = ParserRegistryService(db)
        cfg = ParserConfig.model_validate(VALID_CUSTOM_APP_CONFIG)
        rep = ValidationReport(
            tested_sample_count=10,
            passed_sample_count=10,
            validation_score=1.0,
            accepted=True,
            threshold=0.95,
        )
        pv1, created1 = reg.register_parser(cfg, rep, generation_source="llm", status="active")
        # Even with a different format_name, identical regex/mapping fingerprint deduplicates!
        cfg_clone = ParserConfig.model_validate({**VALID_CUSTOM_APP_CONFIG, "format_name": "duplicate_alias_log"})
        pv2, created2 = reg.register_parser(cfg_clone, rep, generation_source="llm", status="active")
        assert created1 is True
        assert created2 is False
        assert pv1.id == pv2.id


def test_llm_refinement_and_max_retries_failure(client, test_env, monkeypatch):
    bad_attempt = {
        **VALID_CUSTOM_APP_CONFIG,
        "format_name": "refinement_test_log",
        # Intentionally broken header regex (expects `::` instead of space)
        "header_pattern": r"^(?P<timestamp>\S+)::(?P<level>\S+)::(?P<message>.*)$",
    }
    fixed_attempt = {
        **VALID_CUSTOM_APP_CONFIG,
        "format_name": "refinement_test_log",
    }

    mock_refine = CountingMockLLMProvider([bad_attempt, fixed_attempt])
    monkeypatch.setattr("app.llm.discovery.get_llm_provider", lambda: mock_refine)

    sample_file = FIXTURES_DIR / "custom_app_sample.log"
    with sample_file.open("rb") as f:
        up = client.post("/api/v1/uploads", files={"file": ("refine.log", f, "text/plain")})
    proc = client.post(f"/api/v1/uploads/{up.json()['id']}/process")
    job = client.get(f"/api/v1/jobs/{proc.json()['id']}").json()
    assert job["status"] == "completed"
    assert job["llm_invocation_count"] == 2  # Failed attempt 1 -> refined -> passed attempt 2!
    assert mock_refine.calls == 2

    # Now test 3 consecutive invalid attempts -> marked 'needs_review', never active, job fails gracefully
    always_bad = CountingMockLLMProvider([bad_attempt, bad_attempt, bad_attempt])
    monkeypatch.setattr("app.llm.discovery.get_llm_provider", lambda: always_bad)
    with sample_file.open("rb") as f:
        up_fail = client.post("/api/v1/uploads", files={"file": ("unparseable_custom.log", f, "text/plain")})
    proc_fail = client.post(
        f"/api/v1/uploads/{up_fail.json()['id']}/process",
        json={"force_rediscover": True},
    )
    job_fail = client.get(f"/api/v1/jobs/{proc_fail.json()['id']}").json()
    assert job_fail["status"] == "failed"
    assert job_fail["llm_invocation_count"] == 3
    assert "needs_review" in (job_fail["error_message"] or "")
    assert always_bad.calls == 3

    with test_env["session_factory"]() as db:
        pv_failed = db.scalar(
            select(ParserVersion).where(ParserVersion.id == job_fail["parser_version_id"])
        )
        assert pv_failed is not None
        assert pv_failed.status == "needs_review"


def test_custom_json_log_discovery_and_missing_api_key_message(client, monkeypatch):
    json_lines = [
        json.dumps(
            {
                "ts": f"2026-04-01T12:00:0{i}Z",
                "svc": "telemetry-agent",
                "lvl": "INFO" if i % 2 == 0 else "WARN",
                "msg": f"Metric sample {i}",
                "trace_id": f"tr-json-{i}",
                "cpu_usage_percent": 42.5 + i,
            }
        )
        for i in range(8)
    ]
    json_payload = ("\n".join(json_lines) + "\n").encode("utf-8")

    # 1. Missing placeholder API key produces actionable error message
    monkeypatch.setenv("MISTRAL_API_KEY", "your_mistral_api_key_here")
    from app.core.config import get_settings

    get_settings.cache_clear()
    up_nokey = client.post(
        "/api/v1/uploads", files={"file": ("telemetry.jsonl", json_payload, "application/json")}
    )
    proc_nokey = client.post(f"/api/v1/uploads/{up_nokey.json()['id']}/process")
    job_nokey = client.get(f"/api/v1/jobs/{proc_nokey.json()['id']}").json()
    assert job_nokey["status"] == "failed"
    assert "MISTRAL_API_KEY" in (job_nokey["error_message"] or "")

    # 2. Mocked LLM JSON parser discovery succeeds & extracts dynamic cpu_usage_percent
    monkeypatch.setenv("MISTRAL_API_KEY", "test-key")
    get_settings.cache_clear()
    json_cfg = {
        "format_name": "telemetry_agent_json",
        "parser_type": "json",
        "description": "Custom JSON telemetry logs with cpu_usage_percent and trace_id",
        "format_signatures": ['"cpu_usage_percent"', '"svc"'],
        "json_required_keys": ["ts", "svc", "lvl", "msg"],
        "required_fields": ["timestamp", "level", "service", "message"],
        "field_mappings": {
            "ts": "timestamp",
            "svc": "service",
            "lvl": "level",
            "msg": "message",
        },
        "timestamp_formats": ["ISO8601"],
        "severity_mapping": {"WARN": "WARNING"},
        "new_fields": [
            {
                "name": "cpu_usage_percent",
                "data_type": "float",
                "description": "CPU utilization percentage",
                "unit": "percent",
                "category": "metric",
                "source_field": "raw_log",
                "json_path": "cpu_usage_percent",
                "example_values": [42.5],
                "reason": "Measured telemetry metric not in canonical HTTP/duration fields",
            }
        ],
        "multiline_strategy": "single_line",
    }
    mock_llm = CountingMockLLMProvider([json_cfg])
    monkeypatch.setattr("app.llm.discovery.get_llm_provider", lambda: mock_llm)

    proc_ok = client.post(f"/api/v1/uploads/{up_nokey.json()['id']}/process")
    job_ok = client.get(f"/api/v1/jobs/{proc_ok.json()['id']}").json()
    assert job_ok["status"] == "completed"
    assert job_ok["parsed_records"] == 8
    assert job_ok["format_name"] == "telemetry_agent_json"

    ext_csv = client.get(f"/api/v1/jobs/{job_ok['id']}/download?mode=extended").text
    assert "cpu_usage_percent" in ext_csv.splitlines()[0]

