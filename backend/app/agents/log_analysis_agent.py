"""Log Analysis Agent: Drain3 mining, cached LLM template classification, embeddings, and anomaly tools."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import safe_commit
from app.llm.providers.base import BaseLLMProvider
from app.models.analysis import EventTemplateRecord
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer
from app.tools.event_tools import EventAnalysisToolkit


def run_log_analysis_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    analysis_run_id = state["analysis_run_id"]
    run_dir = settings.analysis_dir / analysis_run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    decision = state.get("supervisor_decision") or {}
    is_reinvestigation = decision.get("action") == "reinvestigate"
    attempt_num = int((state.get("retry_counts") or {}).get("log_analysis", 0)) + (1 if not is_reinvestigation else 1)

    trace = tracer.start_agent_execution(
        agent_name="log_analysis",
        task_type="reinvestigate_events" if is_reinvestigation else "semantic_event_analysis",
        parent_task="supervisor",
        parallel_group=None if is_reinvestigation else "day1_specialists",
        attempt_number=attempt_num,
        input_summary={
            "dataset": state.get("dataset_id"),
            "is_reinvestigation": is_reinvestigation,
            "task": decision.get("reinvestigation_task"),
        },
    )

    toolkit = EventAnalysisToolkit(db=db, tracer=tracer, trace_id=trace.id, provider=provider)
    csv_path = Path(state["parsed_artifact_ref"])
    enriched_path = Path(state.get("enriched_logs_ref") or (run_dir / "enriched_logs.parquet"))
    templates_path = Path(state.get("templates_ref") or (run_dir / "event_templates.json"))
    classifications_path = Path(state.get("classifications_ref") or (run_dir / "event_classifications.json"))
    embeddings_path = Path(state.get("embeddings_ref") or (run_dir / "embeddings.npz"))

    # Targeted reinvestigation branch: fetch missing raw log evidence without re-mining whole dataset
    if is_reinvestigation and enriched_path.exists():
        rows = toolkit.retrieve_log_evidence(enriched_path)
        ev_ids = [r["log_id"] for r in rows[:5]]
        updated_findings: List[Dict[str, Any]] = []
        for f in list(state.get("event_findings") or []):
            if not f.get("supporting_log_ids") and ev_ids:
                f = {**f, "supporting_log_ids": ev_ids}
            updated_findings.append(f)
        summary = f"Reinvestigation retrieved {len(rows)} verified log records from DuckDB."
        ev = tracer.finish_agent_execution(
            trace, status="completed", decision_summary=summary, findings_produced=len(updated_findings)
        )
        return {
            "event_findings": updated_findings,
            "evidence_refs": rows,
            "_needs_revalidation": True,
            "agent_trace": [ev],
        }

    schema_profile = state.get("schema_profile") or {}
    toolkit.inspect_dataset_profile(schema_profile)
    # In replay mode (cutoff_timestamp set), never pull cross-run templates that may post-date cutoff!
    hist_templates = (
        set()
        if state.get("cutoff_timestamp")
        else toolkit.get_event_history(str(state.get("dataset_id") or "unknown"))
    )

    # 1. Drain3 template mining with chronological isolation
    mine_res = toolkit.mine_event_templates(
        csv_path=csv_path,
        enriched_parquet_path=enriched_path,
        templates_json_path=templates_path,
        known_reference_templates=hist_templates if len(hist_templates) >= 5 else None,
    )
    templates = mine_res["templates"]
    enriched_records = mine_res["enriched_records"]

    # 2. LLM Template Classification (cached in PostgreSQL)
    use_llm = bool((state.get("config") or {}).get("use_llm_classification", True))
    cls_res = toolkit.classify_event_templates(
        dataset=str(state.get("dataset_id") or "unknown"),
        templates=templates,
        classifications_json_path=classifications_path,
        enriched_parquet_path=enriched_path,
        use_llm=use_llm,
    )
    by_event_id = cls_res["by_event_id"]

    # 3. Semantic embeddings & novelty scoring
    emb_res = toolkit.compute_embeddings_and_novelty(templates, embeddings_path)
    novelty_scores = emb_res.get("novelty_scores", {})

    # Persist EventTemplateRecord rows in DB
    for t in templates[:500]:
        db.add(
            EventTemplateRecord(
                analysis_run_id=analysis_run_id,
                dataset=str(state.get("dataset_id") or "unknown"),
                event_id=t["event_id"],
                template_text=t["template_text"],
                sample_count=t["count"],
                is_novel=bool(t["is_novel"]),
                semantic_novelty_score=float(novelty_scores.get(t["event_id"], 0.0)),
                first_seen_run_id=str(state.get("run_id") or ""),
                schema_version=settings.classification_schema_version,
            )
        )
    safe_commit(db)

    # 4. Dynamic detector invocation based on dataset characteristics
    findings: List[Dict[str, Any]] = []
    detectors_executed: List[str] = ["Drain3", f"Embeddings ({emb_res['backend']})"]
    skipped: List[Dict[str, str]] = []
    limitations: List[str] = []

    if cls_res.get("provider_error"):
        limitations.append(
            f"LLM event classification fell back to deterministic heuristic rules ({cls_res['provider_error']})."
        )

    rare = toolkit.detect_rare_events(templates, by_event_id, mine_res["total_records"])
    findings.extend(rare)
    detectors_executed.append("rare_event_detector")

    unseen = toolkit.detect_unseen_events(templates, by_event_id, novelty_scores)
    findings.extend(unseen)
    detectors_executed.append("unseen_event_detector")

    if float(schema_profile.get("timestamp_coverage_pct") or 0.0) > 0.0 and mine_res["total_records"] >= 6:
        win_candidates = (state.get("analysis_plan") or {}).get("window_candidates_seconds") or [60]
        spikes = toolkit.detect_event_frequency_spikes(
            enriched_records, by_event_id, window_seconds=int(win_candidates[-1])
        )
        findings.extend(spikes)
        detectors_executed.append("event_frequency_spike_detector")
    else:
        skipped.append(
            {"method": "event_frequency_spike_detector", "reason": "Insufficient timestamped records"}
        )

    sem_nov = toolkit.detect_semantic_novelty_findings(templates, by_event_id, novelty_scores)
    findings.extend(sem_nov)
    detectors_executed.append("semantic_novelty_detector")

    if (state.get("config") or {}).get("enable_sequence_analysis", True):
        seq = toolkit.analyze_event_sequences(enriched_records)
        if seq:
            findings.extend(seq)
        detectors_executed.append("sequence_transition_detector")

    summary = (
        f"Mined {mine_res['unique_templates']} Drain3 templates ({mine_res['novel_templates']} novel), "
        f"classified via {cls_res['model_version']} (cache_hits={cls_res['cache_hits']}), "
        f"produced {len(findings)} semantic/event anomaly signals."
    )
    ev = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=summary,
        findings_produced=len(findings),
        llm_model=cls_res["model_version"] if cls_res["llm_calls"] > 0 else None,
        total_tokens=cls_res.get("total_tokens") or None,
        output_summary={"unique_templates": mine_res["unique_templates"], "findings": len(findings)},
    )

    return {
        "enriched_logs_ref": str(enriched_path),
        "templates_ref": str(templates_path),
        "classifications_ref": str(classifications_path),
        "embeddings_ref": str(embeddings_path),
        "event_findings": findings,
        "event_summary": {
            "unique_templates": mine_res["unique_templates"],
            "novel_templates": mine_res["novel_templates"],
            "novel_event_ids": [t["event_id"] for t in templates if t["is_novel"]][:20],
            "classification_model": cls_res["model_version"],
            "cache_hits": cls_res["cache_hits"],
            "embedding_backend": emb_res["backend"],
            "detectors_executed": detectors_executed,
        },
        "limitations": limitations,
        "skipped_methods": skipped,
        "artifact_paths": {
            "enriched_logs_parquet": str(enriched_path),
            "event_templates_json": str(templates_path),
            "event_classifications_json": str(classifications_path),
            "embeddings_npz": str(embeddings_path),
        },
        "completed_tasks": ["log_analysis"],
        "llm_call_count": int(cls_res.get("llm_calls") or 0),
        "agent_trace": [ev],
    }
