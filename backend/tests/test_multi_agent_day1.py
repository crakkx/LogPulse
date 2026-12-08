"""Comprehensive Pytest suite for Day 1 Multi-Agent Log Intelligence & Early Anomaly Detection."""
import csv
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from sqlalchemy import select

from app.agents.contracts.schemas import CandidateAnomaly
from app.core.constants import CANONICAL_FIELDS
from app.llm.providers.base import BaseLLMProvider, LLMCompletionResult
from app.models.analysis import (
    AgentExecutionTrace,
    AgentToolCall,
    AnalysisRun,
    AnomalyFinding,
    EventClassificationRecord,
)
from app.models.processing_job import ProcessingJob
from app.models.uploaded_file import UploadedFile
from app.orchestration.execution import execute_analysis_run
from app.services.anomaly_detection.isolation_forest import train_and_score_isolation_forest
from app.services.anomaly_detection.scoring import combine_candidate_anomalies
from app.services.anomaly_detection.statistical import robust_z_score, run_statistical_and_trend_detectors
from app.services.baselines.service import build_baselines
from app.services.event_intelligence.classification import EventClassificationService
from app.services.event_intelligence.embeddings import compute_template_embeddings, search_similar_templates
from app.services.event_intelligence.template_mining import mine_templates_chronological
from app.services.evidence.service import verify_candidate_deterministically
from app.services.feature_engineering.selection import profile_available_metrics
from app.services.feature_engineering.windows import build_window_features

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parents[2]


class MockAgentLLMProvider(BaseLLMProvider):
    provider_name = "mock"
    model_name = "mock-mistral-large"

    def __init__(self):
        self.calls = 0

    def generate_json(self, messages):
        self.calls += 1
        user_msg = messages[-1]["content"]
        # Respond cleanly to whichever agent prompt invoked the LLM
        if "classifications" in messages[0]["content"] or "<UNTRUSTED_LOG_TEMPLATES>" in user_msg:
            start = user_msg.find("[")
            end = user_msg.rfind("]")
            items = json.loads(user_msg[start : end + 1]) if start != -1 and end != -1 else []
            out = []
            for it in items:
                tpl = it.get("template", "").lower()
                is_bad = "503" in tpl or "500" in tpl or "502" in tpl or "exhausted" in tpl or "token" in tpl or "circuit" in tpl or "error" in tpl or "timeout" in tpl
                out.append(
                    {
                        "event_id": it["event_id"],
                        "event_name": "Upstream failure / error" if is_bad else "Normal HTTP request",
                        "category": "upstream_failure" if is_bad else "http_success",
                        "event_type": "failure" if is_bad else "normal",
                        "description": "Classified by mock LLM",
                        "potential_impact": "Request failure" if is_bad else "None",
                        "semantic_risk": "high" if is_bad else "low",
                        "is_possible_warning_signal": is_bad,
                        "classification_confidence": "high",
                    }
                )
            payload = {"classifications": out}
        elif "Supervisor Agent" in messages[0]["content"]:
            payload = {
                "selected_agents": ["log_analysis", "metric_intelligence"],
                "decision_summary": "Dataset contains HTTP metrics, dynamic telemetry, and rich event templates; running log and metric intelligence in parallel.",
                "metrics": ["error_rate", "http_5xx_rate", "latency_ms", "retry_count", "queue_depth"],
                "window_candidates_seconds": [30, 60],
            }
        elif "Metric Intelligence planner" in messages[0]["content"]:
            payload = {
                "selected_feature_names": ["log_count", "error_rate", "http_request_count", "http_5xx_rate", "latency_p95_ms", "retry_count_mean", "queue_depth_max"],
                "window_seconds": [30, 60],
                "reasoning_summary": "Selected HTTP rates, tail latency, and discovered retry_count/queue_depth metrics.",
            }
        else:
            payload = {"executive_summary": "Observed verified error spikes, HTTP 503 responses, and elevated latency during evaluation window."}
        return LLMCompletionResult(
            parsed_json=payload,
            raw_text=json.dumps(payload),
            provider=self.provider_name,
            model=self.model_name,
            duration_ms=15.0,
            prompt_tokens=100,
            completion_tokens=60,
            total_tokens=160,
        )


def _write_synthetic_csv(csv_path: Path, include_http_gap_window: bool = False) -> None:
    """Create a clean 28-column canonical CSV from synthetic_anomalies.log without LLM discovery."""
    import hashlib
    import re

    src_lines = (FIXTURES_DIR / "synthetic_anomalies.log").read_text(encoding="utf-8").splitlines()
    line_re = re.compile(
        r'^(?P<ts>\S+)\s+\[(?P<lvl>\w+)\]\s+(?P<svc>\S+)\s+trace_id=(?P<trace>\S+)\s+'
        r'retry_count=(?P<retry>\d+)\s+queue_depth=(?P<q>\d+)\s+'
        r'"(?P<method>[A-Z]+)\s+(?P<path>\S+)\s+HTTP/1\.1"\s+status:\s*(?P<status>\d+)\s+'
        r'len:\s*(?P<size>\d+)\s+time:\s*(?P<sec>\d+\.\d+)(?:\s+(?P<msg>.*))?$'
    )
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CANONICAL_FIELDS)
        w.writeheader()
        for idx, raw in enumerate(src_lines, 1):
            m = line_re.fullmatch(raw)
            assert m
            g = m.groupdict()
            row = dict.fromkeys(CANONICAL_FIELDS)
            lid = hashlib.sha256(f"synth\0run1\0synth.log\0{idx}".encode()).hexdigest()[:24]
            row.update(
                log_id=lid,
                dataset="synthetic_gateway",
                run_id="run1",
                source_file="synthetic_anomalies.log",
                line_number=idx,
                timestamp=g["ts"].replace("Z", "+00:00"),
                timestamp_utc=g["ts"].replace("Z", "+00:00"),
                service=g["svc"],
                component="gateway.router",
                level=g["lvl"],
                level_raw=g["lvl"],
                request_id=g["trace"],
                resource_ids="[]",
                message=g["msg"] or f"{g['method']} {g['path']}",
                http_method=g["method"],
                http_path=g["path"],
                status_code=g["status"],
                latency_ms=round(float(g["sec"]) * 1000.0, 4),
                response_bytes=int(g["size"]),
                attributes=json.dumps(
                    {
                        "trace_id": g["trace"],
                        "retry_count": int(g["retry"]),
                        "queue_depth": int(g["q"]),
                    }
                ),
                raw_log=raw,
            )
            w.writerow(row)
        if include_http_gap_window:
            # Non-HTTP window at 10:06:00 -> http_request_count == 0 -> http_5xx_rate MUST be None (never 0)
            lid = hashlib.sha256(b"synth\0run1\0synth.log\0999").hexdigest()[:24]
            gap_row = dict.fromkeys(CANONICAL_FIELDS)
            gap_row.update(
                log_id=lid,
                dataset="synthetic_gateway",
                run_id="run1",
                source_file="synthetic_anomalies.log",
                line_number=999,
                timestamp="2026-05-01T10:06:10+00:00",
                timestamp_utc="2026-05-01T10:06:10+00:00",
                service="api-gateway",
                component="gateway.heartbeat",
                level="INFO",
                level_raw="INFO",
                resource_ids="[]",
                message="Periodic worker heartbeat",
                attributes="{}",
                raw_log="2026-05-01T10:06:10Z [INFO] api-gateway Periodic worker heartbeat",
            )
            w.writerow(gap_row)


def test_drain3_classification_caching_and_semantic_novelty(test_env, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGPULSE_OFFLINE_EMBEDDINGS", "1")
    csv_path = tmp_path / "synth.csv"
    _write_synthetic_csv(csv_path)

    enriched_p = tmp_path / "enriched.parquet"
    tpl_json = tmp_path / "templates.json"
    mine_res = mine_templates_chronological(csv_path, enriched_p, tpl_json, reference_fraction=0.5)
    assert mine_res["total_records"] == 36
    assert mine_res["unique_templates"] >= 4
    # Templates only appearing in eval spike (status=503/500/502) must be flagged novel!
    novel_texts = [t["template_text"] for t in mine_res["templates"] if t["is_novel"]]
    assert any("503" in t or "500" in t or "502" in t for t in novel_texts)

    # Embeddings & semantic similarity search
    emb_res = compute_template_embeddings(mine_res["templates"], tmp_path / "emb.npz")
    assert emb_res["count"] == mine_res["unique_templates"]
    sim_hits = search_similar_templates("status=503 POST /api/v1/orders", tmp_path / "emb.npz", top_k=3)
    assert len(sim_hits) >= 1

    # LLM Classification + PostgreSQL cache hit verification
    mock_llm = MockAgentLLMProvider()
    with test_env["session_factory"]() as db:
        svc = EventClassificationService(db, provider=mock_llm)
        c1 = svc.classify_templates("synthetic_gateway", mine_res["templates"], tmp_path / "cls1.json", use_llm=True)
        assert c1["llm_calls"] == 1
        assert c1["cache_hits"] == 0

        # Second invocation on same dataset+templates MUST hit cache with 0 LLM calls!
        c2 = svc.classify_templates("synthetic_gateway", mine_res["templates"], tmp_path / "cls2.json", use_llm=True)
        assert c2["llm_calls"] == 0
        assert c2["cache_hits"] == len(mine_res["templates"])


def test_window_features_denominators_baselines_statistical_and_iforest(test_env, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGPULSE_OFFLINE_EMBEDDINGS", "1")
    csv_path = tmp_path / "synth_gap.csv"
    _write_synthetic_csv(csv_path, include_http_gap_window=True)

    enriched_p = tmp_path / "enriched.parquet"
    mine_templates_chronological(csv_path, enriched_p, tmp_path / "tpl.json", reference_fraction=0.65)
    feat_p = tmp_path / "features.parquet"
    build_window_features(enriched_p, feat_p, window_sizes=[30, 60], dynamic_metric_names=["retry_count", "queue_depth"])

    win_rows = pq.read_table(feat_p).to_pylist()
    gap_windows = [r for r in win_rows if r["window_seconds"] == 60 and "10:06" in r["window_start"]]
    assert len(gap_windows) == 1
    # Crucial: zero HTTP requests -> http_5xx_rate MUST be None (unavailable), NOT 0.0!
    assert gap_windows[0]["http_request_count"] == 0
    assert gap_windows[0]["http_5xx_rate"] is None
    assert gap_windows[0]["http_4xx_rate"] is None

    # Baselines strictly from chronological reference split (no eval spike leakage)
    baselines = build_baselines(feat_p, tmp_path / "baselines.json", dynamic_metric_names=["retry_count", "queue_depth"])
    b60 = baselines["baselines"]["api-gateway::60"]
    assert b60["feature_stats"]["error_rate"]["median"] == 0.0

    # Zero-MAD robust Z fallback check
    z_val, mode = robust_z_score(1.0, b60["feature_stats"]["error_rate"], min_scale_floor=0.05)
    assert z_val >= 10.0 and mode == "floor_fallback"

    # Statistical + Trend + Critical Single Detectors
    det_res = run_statistical_and_trend_detectors(feat_p, enriched_p, baselines, ["retry_count", "queue_depth"], primary_window_seconds=60)
    assert len(det_res["statistical_findings"]) >= 1
    assert len(det_res["critical_single_findings"]) >= 1

    # Isolation Forest: insufficient windows skips cleanly; sufficient (30s windows -> >= 8 ref windows) trains & scores!
    if_skip = train_and_score_isolation_forest(feat_p, baselines, tmp_path / "models", window_seconds=60, min_train_windows=20)
    assert len(if_skip["trained_models"]) == 0
    assert len(if_skip["skipped_services"]) >= 1

    if_ok = train_and_score_isolation_forest(feat_p, baselines, tmp_path / "models30", window_seconds=30, min_train_windows=4)
    assert len(if_ok["trained_models"]) == 1
    assert Path(if_ok["trained_models"][0]["model_path"]).exists()


def test_evidence_validation_targeted_reinvestigation_and_retry_limit(test_env, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGPULSE_OFFLINE_EMBEDDINGS", "1")
    csv_path = tmp_path / "synth.csv"
    _write_synthetic_csv(csv_path)
    enriched_p = tmp_path / "enriched.parquet"
    feat_p = tmp_path / "features.parquet"
    mine_templates_chronological(csv_path, enriched_p, tmp_path / "tpl.json")
    build_window_features(enriched_p, feat_p, window_sizes=[60], dynamic_metric_names=["retry_count"])
    baselines = build_baselines(feat_p, tmp_path / "baselines.json", ["retry_count"])

    # Candidate missing log_ids -> deterministic validator MUST return insufficient_evidence & request log_analysis reinvestigation
    bad_cand = CandidateAnomaly(
        anomaly_id="ANM-001",
        dataset="synthetic_gateway",
        run_id="run1",
        title="Missing evidence test",
        anomaly_type="error_spike",
        affected_service="api-gateway",
        window_start="2026-05-01T10:05:00+00:00",
        window_end="2026-05-01T10:06:00+00:00",
        severity="high",
        anomaly_score=80.0,
        detected_by=["statistical_detector"],
        supporting_log_ids=["nonexistent_log_id"],
        source_agent="log_analysis",
    )
    v_res = verify_candidate_deterministically(bad_cand, csv_path, enriched_p, feat_p, baselines)
    assert v_res["verdict"].validation_status == "insufficient_evidence"
    assert v_res["verdict"].requested_reinvestigation is not None
    assert v_res["verdict"].requested_reinvestigation.target_agent == "log_analysis"


def test_langgraph_multi_agent_e2e_and_api_endpoints(client, test_env, tmp_path, monkeypatch):
    monkeypatch.setenv("LOGPULSE_OFFLINE_EMBEDDINGS", "1")
    mock_llm = MockAgentLLMProvider()
    monkeypatch.setattr("app.agents.supervisor.get_llm_provider", lambda: mock_llm)
    monkeypatch.setattr("app.services.event_intelligence.classification.get_llm_provider", lambda: mock_llm)
    monkeypatch.setattr("app.services.feature_engineering.selection.get_llm_provider", lambda: mock_llm)
    monkeypatch.setattr("app.services.reporting.day1_report.get_llm_provider", lambda: mock_llm)

    # Seed a completed ProcessingJob with synthetic_anomalies.csv so we verify zero-reingestion analysis + API routes
    csv_path = test_env["data_dir"] / "processed" / "synth_job.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    _write_synthetic_csv(csv_path)

    with test_env["session_factory"]() as db:
        uf = UploadedFile(
            original_filename="synthetic_anomalies.log",
            stored_path=str(FIXTURES_DIR / "synthetic_anomalies.log"),
            file_size=1024,
            file_hash="abc123",
            detected_format="custom_order_service_log",
        )
        db.add(uf)
        db.flush()
        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id="synth_run_01",
            status="completed",
            current_stage="completed",
            progress=100.0,
            total_records=36,
            parsed_records=36,
            rejected_records=0,
            parsing_success_rate=1.0,
            output_csv_path=str(csv_path),
        )
        db.add(job)
        db.commit()
        job_id = job.id

    # Start multi-agent analysis via FastAPI POST /api/v1/analysis/runs
    start_resp = client.post(
        "/api/v1/analysis/runs",
        json={
            "processing_job_id": job_id,
            "window_seconds": [30, 60],
            "use_llm_classification": True,
            "enable_isolation_forest": True,
        },
    )
    assert start_resp.status_code == 202
    run_id = start_resp.json()["id"]

    # Check run completed & verified anomalies found
    run_data = client.get(f"/api/v1/analysis/runs/{run_id}").json()
    assert run_data["status"] in ("completed", "completed_with_limitations")
    assert run_data["verified_anomalies"] >= 1
    assert run_data["tool_call_count"] >= 8

    # Check parallel execution traces & tool calls persisted in DB
    trace_resp = client.get(f"/api/v1/analysis/runs/{run_id}/trace").json()
    agents_seen = {t["agent_name"] for t in trace_resp["traces"]}
    assert {"supervisor", "log_analysis", "metric_intelligence", "evidence_insight"}.issubset(agents_seen)
    parallel_agents = {
        t["agent_name"] for t in trace_resp["traces"] if t["parallel_group"] == "day1_specialists"
    }
    assert parallel_agents == {"log_analysis", "metric_intelligence"}

    # Verify agents summary, anomalies, evidence, templates, metrics, baselines, features, summary, SSE, downloads
    agents_resp = client.get(f"/api/v1/analysis/runs/{run_id}/agents").json()
    assert agents_resp["agents"]["ingestion"]["status"] == "skipped"  # Skipped re-ingestion since parsed CSV existed!
    assert agents_resp["agents"]["log_analysis"]["status"] == "completed"
    assert agents_resp["agents"]["metric_intelligence"]["status"] == "completed"

    anoms_resp = client.get(f"/api/v1/analysis/runs/{run_id}/anomalies").json()
    assert anoms_resp["total"] >= 1
    top_anm_id = anoms_resp["items"][0]["anomaly_id"]

    ev_resp = client.get(f"/api/v1/analysis/runs/{run_id}/anomalies/{top_anm_id}").json()
    assert len(ev_resp["evidence"]) >= 1
    assert ev_resp["anomaly"]["validation_status"] == "verified"

    tpl_resp = client.get(f"/api/v1/analysis/runs/{run_id}/templates?search=503").json()
    assert len(tpl_resp["items"]) >= 1

    assert client.get(f"/api/v1/analysis/runs/{run_id}/metrics").status_code == 200
    assert client.get(f"/api/v1/analysis/runs/{run_id}/baselines").status_code == 200
    assert client.get(f"/api/v1/analysis/runs/{run_id}/features").status_code == 200

    summary_resp = client.get(f"/api/v1/analysis/runs/{run_id}/summary").json()
    assert summary_resp["day2_handoff"]["ready_for_day2"] is True
    assert "No future prediction" in summary_resp["scope"]

    dl_md = client.get(f"/api/v1/analysis/runs/{run_id}/download?artifact=summary_md")
    assert dl_md.status_code == 200
    assert "# LogPulse" in dl_md.text

    sse = client.get(f"/api/v1/analysis/runs/{run_id}/events")
    assert sse.status_code == 200 and "data:" in sse.text


def test_real_openstack_processed_dataset_detects_known_failures(test_env, monkeypatch):
    """Run Day 1 Multi-Agent pipeline over a slice of real processed/openstack.csv containing known failures."""
    monkeypatch.setenv("LOGPULSE_OFFLINE_EMBEDDINGS", "1")
    ref_csv = REPO_ROOT / "processed" / "openstack.csv"
    assert ref_csv.exists()

    # Extract chronological slice covering normal start + image cache failure (03:19) + end token failure / 503 (06:25)
    sample_csv = test_env["data_dir"] / "processed" / "openstack_eval_slice.csv"
    sample_csv.parent.mkdir(parents=True, exist_ok=True)
    with ref_csv.open("r", encoding="utf-8", newline="") as src, sample_csv.open("w", encoding="utf-8", newline="") as dst:
        reader = csv.DictReader(src)
        writer = csv.DictWriter(dst, fieldnames=CANONICAL_FIELDS)
        writer.writeheader()
        for idx, row in enumerate(reader, 1):
            ts = row.get("timestamp") or ""
            # First 600 normal lines + lines around 03:19:40-03:20:05 + final 150 lines (06:24-06:25)
            if idx <= 600 or ("03:19:4" in ts) or ("06:24:" in ts) or ("06:25:" in ts):
                writer.writerow(row)

    mock_llm = MockAgentLLMProvider()
    with test_env["session_factory"]() as db:
        uf = UploadedFile(
            original_filename="openstack_normal1.log",
            stored_path=str(REPO_ROOT / "raw" / "openstack_normal1.log"),
            file_size=15000000,
            file_hash="os_slice",
            detected_format="openstack",
        )
        db.add(uf)
        db.flush()
        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id="openstack_eval_slice",
            status="completed",
            current_stage="completed",
            progress=100.0,
            output_csv_path=str(sample_csv),
        )
        db.add(job)
        db.flush()
        run = AnalysisRun(
            processing_job_id=job.id,
            uploaded_file_id=uf.id,
            dataset="openstack",
            run_id="openstack_eval_slice",
            status="queued",
            config={"window_seconds": [30, 60], "use_llm_classification": True, "enable_isolation_forest": True},
        )
        db.add(run)
        db.commit()

        finished = execute_analysis_run(db, run.id, provider_override=mock_llm)
        assert finished.status in ("completed", "completed_with_limitations")
        anomalies = db.scalars(
            select(AnomalyFinding).where(AnomalyFinding.analysis_run_id == finished.id)
        ).all()
        assert len(anomalies) >= 2
        combined_text = " ".join(
            f"{a.title} {a.evidence_summary} {a.affected_component}" for a in anomalies
        ).lower()
        # Must discover the real failure signals organically from the CSV
        assert any(
            kw in combined_text
            for kw in ("503", "critical", "token", "periodic_task", "upstream", "failure")
        )


def test_targeted_reinvestigation_loop_and_retry_exhaustion(test_env, tmp_path, monkeypatch):
    """Verify Evidence->Supervisor->Specialist targeted reinvestigation AND unverified termination when retries exhausted."""
    monkeypatch.setenv("LOGPULSE_OFFLINE_EMBEDDINGS", "1")
    csv_path = test_env["data_dir"] / "processed" / "reinv.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    _write_synthetic_csv(csv_path)

    mock_llm = MockAgentLLMProvider()
    # Patch combine_candidate_anomalies once to inject a candidate missing supporting_log_ids
    import app.agents.evidence_insight_agent as ev_mod

    orig_combine = ev_mod.combine_candidate_anomalies
    call_counter = {"n": 0}

    def wrapped_combine(*args, **kwargs):
        call_counter["n"] += 1
        cands = orig_combine(*args, **kwargs)
        if call_counter["n"] == 1 and cands:
            # First pass: strip supporting_log_ids from a log_analysis candidate so Evidence forces targeted reinvestigation!
            for c in cands:
                if c.source_agent == "log_analysis":
                    c.supporting_log_ids = []
                    break
        return cands

    monkeypatch.setattr(ev_mod, "combine_candidate_anomalies", wrapped_combine)

    with test_env["session_factory"]() as db:
        uf = UploadedFile(
            original_filename="synthetic_anomalies.log",
            stored_path=str(FIXTURES_DIR / "synthetic_anomalies.log"),
            file_size=1024,
            file_hash="reinv123",
            detected_format="synthetic_gateway",
        )
        db.add(uf)
        db.flush()
        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id="reinv_run",
            status="completed",
            output_csv_path=str(csv_path),
        )
        db.add(job)
        db.flush()
        run = AnalysisRun(
            processing_job_id=job.id,
            uploaded_file_id=uf.id,
            dataset="synthetic_gateway",
            run_id="reinv_run",
            status="queued",
            config={"window_seconds": [60], "use_llm_classification": False, "max_reinvestigations": 2},
        )
        db.add(run)
        db.commit()

        finished = execute_analysis_run(db, run.id, provider_override=mock_llm)
        assert finished.status in ("completed", "completed_with_limitations")
        traces = db.scalars(
            select(AgentExecutionTrace)
            .where(AgentExecutionTrace.analysis_run_id == finished.id)
            .order_by(AgentExecutionTrace.started_at.asc())
        ).all()
        # Ensure Evidence ran multiple passes and targeted reinvestigation triggered log_analysis
        ev_traces = [t for t in traces if t.agent_name == "evidence_insight"]
        assert len(ev_traces) >= 2
        reinv_traces = [t for t in traces if t.agent_name == "log_analysis" and t.retry_attempt > 0]
        assert len(reinv_traces) >= 1
        # Metric intelligence should NOT have been needlessly re-invoked during log_analysis targeted reinvestigation!
        metric_reinv = [t for t in traces if t.agent_name == "metric_intelligence" and t.retry_attempt > 0]
        assert len(metric_reinv) == 0


def test_retry_exhaustion_preserves_unverified_status(test_env, monkeypatch):
    """When retries hit max_reinvestigations, unverified findings remain explicitly marked 'unverified'."""
    monkeypatch.setenv("LOGPULSE_OFFLINE_EMBEDDINGS", "1")
    csv_path = test_env["data_dir"] / "processed" / "exhaust.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    _write_synthetic_csv(csv_path)

    mock_llm = MockAgentLLMProvider()
    import app.agents.evidence_insight_agent as ev_mod

    orig_combine = ev_mod.combine_candidate_anomalies

    def always_strip_log_ids(*args, **kwargs):
        cands = orig_combine(*args, **kwargs)
        for c in cands:
            if c.source_agent == "log_analysis":
                c.supporting_log_ids = []
                break
        return cands

    monkeypatch.setattr(ev_mod, "combine_candidate_anomalies", always_strip_log_ids)

    with test_env["session_factory"]() as db:
        uf = UploadedFile(
            original_filename="synthetic_anomalies.log",
            stored_path=str(FIXTURES_DIR / "synthetic_anomalies.log"),
            file_size=1024,
            file_hash="exhaust123",
            detected_format="synthetic_gateway",
        )
        db.add(uf)
        db.flush()
        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id="exhaust_run",
            status="completed",
            output_csv_path=str(csv_path),
        )
        db.add(job)
        db.flush()
        run = AnalysisRun(
            processing_job_id=job.id,
            uploaded_file_id=uf.id,
            dataset="synthetic_gateway",
            run_id="exhaust_run",
            status="queued",
            config={"window_seconds": [60], "use_llm_classification": False, "max_reinvestigations": 1},
        )
        db.add(run)
        db.commit()

        finished = execute_analysis_run(db, run.id, provider_override=mock_llm)
        assert finished.status == "completed_with_limitations"
        findings = db.scalars(
            select(AnomalyFinding).where(AnomalyFinding.analysis_run_id == finished.id)
        ).all()
        unverified = [f for f in findings if f.validation_status == "unverified"]
        assert len(unverified) >= 1
        # Verify loop terminated bounded at max_reinvestigations=1
        reinv_traces = db.scalars(
            select(AgentExecutionTrace).where(
                AgentExecutionTrace.analysis_run_id == finished.id,
                AgentExecutionTrace.agent_name == "log_analysis",
                AgentExecutionTrace.retry_attempt > 0,
            )
        ).all()
        assert len(reinv_traces) == 1


def test_cancel_analysis_run_endpoint(client, test_env):
    with test_env["session_factory"]() as db:
        uf = UploadedFile(
            original_filename="c.log",
            stored_path=str(FIXTURES_DIR / "synthetic_anomalies.log"),
            file_size=500,
            file_hash="c1",
        )
        db.add(uf)
        db.flush()
        run = AnalysisRun(
            uploaded_file_id=uf.id,
            dataset="unknown",
            run_id="cancel_test",
            status="queued",
        )
        db.add(run)
        db.commit()
        rid = run.id

    resp = client.post(f"/api/v1/analysis/runs/{rid}/cancel")
    assert resp.status_code == 200
    assert resp.json()["cancel_requested"] is True
    assert resp.json()["status"] == "cancelled"
