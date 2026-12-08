"""FastAPI routes for Unified Day 2 Investigations, Incidents, Predictions, Recommendations, and Replay."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agents.contracts.schemas import AnalysisRunResponse, InvestigationCreateRequest
from app.api.routes.analysis import (
    _get_run_or_404,
    _serialize_run,
    download_analysis_artifact,
    get_analysis_trace,
    start_analysis_run,
)
from app.db.session import get_db
from app.models.analysis import AnalysisRun, Day1Report, ValidationResultRecord
from app.models.analysis_day2 import (
    FinalReportRecord,
    IncidentRecord,
    PredictionRecord,
    PredictionRunRecord,
    RecommendationRecord,
    RecommendationValidationRecord,
    RiskAssessmentRecord,
)

router = APIRouter(prefix="/api/v1", tags=["day2_investigations"])


def _serialize_incident(inc: IncidentRecord) -> Dict[str, Any]:
    return {
        "id": inc.id,
        "analysis_run_id": inc.analysis_run_id,
        "incident_id": inc.incident_id,
        "dataset": inc.dataset,
        "run_id": inc.run_id,
        "title": inc.title,
        "incident_type": inc.incident_type,
        "status": inc.status,
        "severity": inc.severity,
        "confidence_score": inc.confidence_score,
        "confidence_rationale": inc.confidence_rationale,
        "related_anomaly_ids": [a.anomaly_id for a in inc.anomaly_links],
        "affected_services": inc.affected_services,
        "affected_components": inc.affected_components,
        "start_timestamp": inc.start_timestamp,
        "end_timestamp": inc.end_timestamp,
        "context_enrichment": inc.context_enrichment,
        "possible_initiating_event": inc.possible_initiating_event,
        "possible_propagation_sequence": inc.possible_propagation_sequence,
        "alternative_explanations": inc.alternative_explanations,
        "missing_context": inc.missing_context,
        "evidence_references": inc.evidence_refs,
        "relationship_graph": inc.graph_payload,
        "relationships": [
            {
                "source_node": r.source_node,
                "target_node": r.target_node,
                "source_type": r.source_type,
                "target_type": r.target_type,
                "relationship_type": r.relationship_type,
                "evidence_status": r.evidence_status,
                "relationship_score": r.relationship_score,
                "time_delta_seconds": r.time_delta_seconds,
                "evidence_refs": r.evidence_refs,
                "explanation": r.explanation,
            }
            for r in inc.relationships
        ],
        "event_timeline": [
            {
                "sequence_index": ev.sequence_index,
                "timestamp": ev.timestamp,
                "log_id": ev.log_id,
                "anomaly_id": ev.anomaly_id,
                "service": ev.service,
                "component": ev.component,
                "level": ev.level,
                "event_id": ev.event_id,
                "request_id": ev.request_id,
                "resource_ids": ev.resource_ids,
                "evidence_status": ev.evidence_status,
                "summary": ev.summary,
                "raw_log_excerpt": ev.raw_log_excerpt,
            }
            for ev in sorted(inc.timeline_events, key=lambda x: x.sequence_index)
        ],
        "validation_status": inc.validation_status,
        "limitations": inc.limitations,
    }


def _find_incident_or_404(db: Session, incident_id: str, run_id: Optional[str] = None) -> IncidentRecord:
    stmt = (
        select(IncidentRecord)
        .options(
            selectinload(IncidentRecord.anomaly_links),
            selectinload(IncidentRecord.relationships),
            selectinload(IncidentRecord.timeline_events),
        )
    )
    if run_id:
        run = _get_run_or_404(db, run_id)
        stmt = stmt.where(IncidentRecord.analysis_run_id == run.id, IncidentRecord.incident_id == incident_id)
        inc = db.scalar(stmt)
    else:
        inc = db.scalar(stmt.where(IncidentRecord.id == incident_id))
        if inc is None:
            inc = db.scalar(
                stmt.where(IncidentRecord.incident_id == incident_id).order_by(IncidentRecord.created_at.desc())
            )
    if inc is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
    return inc


@router.post("/investigations", response_model=AnalysisRunResponse, status_code=status.HTTP_202_ACCEPTED)
def start_investigation(
    payload: InvestigationCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> AnalysisRunResponse:
    return start_analysis_run(payload=payload, background_tasks=background_tasks, db=db)


@router.get("/investigations", response_model=List[AnalysisRunResponse])
def list_investigations(
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
) -> List[AnalysisRunResponse]:
    rows = db.scalars(select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(limit)).all()
    return [_serialize_run(r) for r in rows]


@router.get("/investigations/{run_id}", response_model=AnalysisRunResponse)
def get_investigation(run_id: str, db: Session = Depends(get_db)) -> AnalysisRunResponse:
    return _serialize_run(_get_run_or_404(db, run_id))


@router.get("/investigations/{run_id}/incidents")
def list_investigation_incidents(
    run_id: str,
    service: Optional[str] = None,
    severity: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    stmt = (
        select(IncidentRecord)
        .options(
            selectinload(IncidentRecord.anomaly_links),
            selectinload(IncidentRecord.relationships),
            selectinload(IncidentRecord.timeline_events),
        )
        .where(IncidentRecord.analysis_run_id == run.id)
        .order_by(IncidentRecord.incident_id.asc())
    )
    if severity:
        stmt = stmt.where(IncidentRecord.severity == severity)
    rows = db.scalars(stmt).all()
    items = [_serialize_incident(inc) for inc in rows]
    if service:
        items = [i for i in items if service in (i.get("affected_services") or [])]
    return {"analysis_run_id": run.id, "total": len(items), "items": items}


@router.get("/investigations/{run_id}/predictions")
def list_investigation_predictions(
    run_id: str,
    service: Optional[str] = None,
    risk_level: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    pred_run = db.scalar(
        select(PredictionRunRecord)
        .where(PredictionRunRecord.analysis_run_id == run.id)
        .order_by(PredictionRunRecord.created_at.desc())
    )
    stmt = (
        select(PredictionRecord)
        .options(selectinload(PredictionRecord.forecasts))
        .where(PredictionRecord.analysis_run_id == run.id)
        .order_by(PredictionRecord.risk_score.desc())
    )
    if service:
        stmt = stmt.where(PredictionRecord.affected_service == service)
    if risk_level:
        stmt = stmt.where(PredictionRecord.risk_level == risk_level)
    preds = db.scalars(stmt).all()
    risks = db.scalars(
        select(RiskAssessmentRecord).where(RiskAssessmentRecord.analysis_run_id == run.id)
    ).all()

    return {
        "analysis_run_id": run.id,
        "prediction_run": (
            {
                "cutoff_timestamp": pred_run.cutoff_timestamp,
                "horizon_minutes": pred_run.horizon_minutes,
                "selected_model": pred_run.selected_model,
                "data_sufficiency_status": pred_run.data_sufficiency_status,
                "backtest_summary": pred_run.backtest_summary,
                "supervised_status": pred_run.supervised_status,
                "supervised_reason": pred_run.supervised_reason,
                "limitations": pred_run.limitations,
            }
            if pred_run
            else None
        ),
        "risk_assessments": [
            {
                "service": r.service,
                "score_type": r.score_type,
                "composite_risk_score": r.composite_risk_score,
                "risk_level": r.risk_level,
                "component_scores": r.component_scores,
                "abstained": r.abstained,
                "abstain_reason": r.abstain_reason,
                "limitations": r.limitations,
            }
            for r in risks
        ],
        "items": [
            {
                "id": p.id,
                "prediction_id": p.prediction_id,
                "prediction_timestamp": p.prediction_timestamp,
                "cutoff_timestamp": p.cutoff_timestamp,
                "affected_service": p.affected_service,
                "prediction_type": p.prediction_type,
                "predicted_issue": p.predicted_issue,
                "forecast_horizon_minutes": p.forecast_horizon_minutes,
                "risk_level": p.risk_level,
                "risk_score": p.risk_score,
                "score_type": p.score_type,
                "forecast_metrics": [
                    {
                        "service": fc.service,
                        "metric_name": fc.metric_name,
                        "model_name": fc.model_name,
                        "window_seconds": fc.window_seconds,
                        "threshold_value": fc.threshold_value,
                        "predicted_breach_timestamp": fc.predicted_breach_timestamp,
                        "backtest_mae": fc.backtest_mae,
                        "backtest_rmse": fc.backtest_rmse,
                        "history_points": fc.history_points,
                        "forecast_points": fc.forecast_points,
                    }
                    for fc in p.forecasts
                ]
                or p.forecast_metrics,
                "precursor_signals": p.precursor_signals,
                "supporting_anomaly_ids": p.supporting_anomaly_ids,
                "supporting_log_ids": p.supporting_log_ids,
                "model_used": p.model_used,
                "confidence_rationale": p.confidence_rationale,
                "limitations": p.limitations,
                "validation_status": p.validation_status,
                "replay_actual_outcome": p.replay_actual_outcome,
            }
            for p in preds
        ],
    }


@router.get("/investigations/{run_id}/recommendations")
def list_investigation_recommendations(
    run_id: str,
    priority: Optional[str] = None,
    action_type: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    stmt = (
        select(RecommendationRecord)
        .where(RecommendationRecord.analysis_run_id == run.id)
        .order_by(RecommendationRecord.recommendation_id.asc())
    )
    if priority:
        stmt = stmt.where(RecommendationRecord.priority == priority)
    if action_type:
        stmt = stmt.where(RecommendationRecord.action_type == action_type)
    rows = db.scalars(stmt).all()
    return {
        "analysis_run_id": run.id,
        "total": len(rows),
        "items": [
            {
                "id": r.id,
                "recommendation_id": r.recommendation_id,
                "incident_id": r.incident_id,
                "prediction_id": r.prediction_id,
                "anomaly_id": r.anomaly_id,
                "priority": r.priority,
                "action_type": r.action_type,
                "action": r.action,
                "justification": r.justification,
                "expected_impact": r.expected_impact,
                "preconditions": r.preconditions,
                "verification_steps": r.verification_steps,
                "possible_risks": r.possible_risks,
                "requires_human_approval": r.requires_human_approval,
                "supporting_log_ids": r.supporting_log_ids,
                "supporting_prediction_ids": r.supporting_prediction_ids,
                "knowledge_source": r.knowledge_source,
                "confidence_rationale": r.confidence_rationale,
                "limitations": r.limitations,
                "validation_status": r.validation_status,
            }
            for r in rows
        ],
    }


@router.get("/investigations/{run_id}/summary")
def get_investigation_summary(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    fr = db.scalar(select(FinalReportRecord).where(FinalReportRecord.analysis_run_id == run.id))
    if fr:
        return fr.summary_payload
    d1 = db.scalar(select(Day1Report).where(Day1Report.analysis_run_id == run.id))
    if d1:
        return d1.summary_payload
    raise HTTPException(status_code=404, detail=f"Report for investigation '{run.id}' is not ready yet")


@router.get("/investigations/{run_id}/trace")
def get_investigation_trace(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    base = get_analysis_trace(run.id, db)
    day2_vals = db.scalars(
        select(RecommendationValidationRecord)
        .where(RecommendationValidationRecord.analysis_run_id == run.id)
        .order_by(RecommendationValidationRecord.created_at.asc())
    ).all()
    base["day2_validation_results"] = [
        {
            "finding_id": v.finding_id,
            "finding_type": v.finding_type,
            "status": v.status,
            "verified_claims": v.verified_claims,
            "unsupported_claims": v.unsupported_claims,
            "validation_errors": v.validation_errors,
            "target_agent": v.target_agent,
            "reinvestigation_task": v.reinvestigation_task,
            "evidence_required": v.evidence_required,
            "attempt_number": v.attempt_number,
        }
        for v in day2_vals
    ]
    return base


@router.get("/investigations/{run_id}/download")
def download_investigation_artifact(
    run_id: str,
    artifact: str = Query(
        default="final_report_md",
        pattern="^(summary_md|summary_json|final_report_md|final_report_json|correlation_graph|predictions|recommendations|anomalies|evidence|agent_trace|templates|classifications|baselines|detector_results|enriched_parquet|features_parquet)$",
    ),
    db: Session = Depends(get_db),
):
    return download_analysis_artifact(run_id=run_id, artifact=artifact, db=db)


@router.get("/incidents/{incident_id}")
def get_incident_detail(
    incident_id: str,
    run_id: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return _serialize_incident(_find_incident_or_404(db, incident_id, run_id=run_id))


@router.get("/incidents/{incident_id}/timeline")
def get_incident_timeline_endpoint(
    incident_id: str,
    run_id: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    inc = _serialize_incident(_find_incident_or_404(db, incident_id, run_id=run_id))
    return {"incident_id": inc["incident_id"], "analysis_run_id": inc["analysis_run_id"], "timeline": inc["event_timeline"]}


@router.get("/incidents/{incident_id}/graph")
def get_incident_graph_endpoint(
    incident_id: str,
    run_id: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    inc = _serialize_incident(_find_incident_or_404(db, incident_id, run_id=run_id))
    return {
        "incident_id": inc["incident_id"],
        "analysis_run_id": inc["analysis_run_id"],
        "graph": inc["relationship_graph"],
        "relationships": inc["relationships"],
    }


@router.get("/incidents/{incident_id}/evidence")
def get_incident_evidence_endpoint(
    incident_id: str,
    run_id: Optional[str] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    inc = _serialize_incident(_find_incident_or_404(db, incident_id, run_id=run_id))
    return {
        "incident_id": inc["incident_id"],
        "analysis_run_id": inc["analysis_run_id"],
        "evidence_references": inc["evidence_references"],
        "timeline": inc["event_timeline"],
    }
