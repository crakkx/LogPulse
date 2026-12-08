"""FastAPI routes for the Run-Isolated Conversational AI Advisor Agent."""
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agents.advisor_agent import run_advisor_turn
from app.agents.contracts.schemas import (
    AdvisorMessageCreateRequest,
    AdvisorMessageResponse,
    AdvisorSessionCreateRequest,
    AdvisorSessionResponse,
    AdvisorToolCallItem,
)
from app.api.routes.analysis import _get_run_or_404
from app.db.session import get_db
from app.models.analysis_day2 import AdvisorMessageRecord, AdvisorSessionRecord

router = APIRouter(prefix="/api/v1/advisor", tags=["conversational_advisor"])


def _serialize_message(m: AdvisorMessageRecord) -> AdvisorMessageResponse:
    return AdvisorMessageResponse(
        id=m.id,
        session_id=m.session_id,
        analysis_run_id=m.analysis_run_id,
        role=m.role,
        content=m.content,
        cited_evidence=m.cited_evidence or {},
        unavailable_info=m.unavailable_info or [],
        needs_clarification=m.needs_clarification,
        llm_model=m.llm_model,
        total_tokens=m.total_tokens,
        latency_ms=m.latency_ms,
        tool_calls=[
            AdvisorToolCallItem(
                tool_name=tc.tool_name,
                sanitized_args=tc.sanitized_args or {},
                output_summary=tc.output_summary or {},
                status=tc.status,
                latency_ms=tc.latency_ms,
            )
            for tc in m.tool_calls
        ],
        created_at=m.created_at,
    )


@router.post("/sessions", response_model=AdvisorSessionResponse, status_code=status.HTTP_201_CREATED)
def create_advisor_session(
    payload: AdvisorSessionCreateRequest,
    db: Session = Depends(get_db),
) -> AdvisorSessionResponse:
    run = _get_run_or_404(db, payload.analysis_run_id)
    title = (payload.title or "").strip() or f"Advisor · {run.dataset}/{run.run_id}"
    sess = AdvisorSessionRecord(
        analysis_run_id=run.id,
        dataset=run.dataset,
        title=title[:250],
    )
    db.add(sess)
    db.commit()
    db.refresh(sess)
    return AdvisorSessionResponse(
        id=sess.id,
        analysis_run_id=sess.analysis_run_id,
        dataset=sess.dataset,
        title=sess.title,
        created_at=sess.created_at,
        updated_at=sess.updated_at,
        messages=[],
    )


@router.get("/sessions", response_model=List[AdvisorSessionResponse])
def list_advisor_sessions(
    analysis_run_id: Optional[str] = None,
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> List[AdvisorSessionResponse]:
    stmt = select(AdvisorSessionRecord).order_by(AdvisorSessionRecord.updated_at.desc()).limit(limit)
    if analysis_run_id:
        run = _get_run_or_404(db, analysis_run_id)
        stmt = stmt.where(AdvisorSessionRecord.analysis_run_id == run.id)
    rows = db.scalars(stmt).all()
    return [
        AdvisorSessionResponse(
            id=s.id,
            analysis_run_id=s.analysis_run_id,
            dataset=s.dataset,
            title=s.title,
            created_at=s.created_at,
            updated_at=s.updated_at,
            messages=[],
        )
        for s in rows
    ]


@router.get("/sessions/{session_id}/messages", response_model=AdvisorSessionResponse)
def get_advisor_session_messages(
    session_id: str, db: Session = Depends(get_db)
) -> AdvisorSessionResponse:
    sess = db.scalar(
        select(AdvisorSessionRecord)
        .options(selectinload(AdvisorSessionRecord.messages).selectinload(AdvisorMessageRecord.tool_calls))
        .where(AdvisorSessionRecord.id == session_id)
    )
    if sess is None:
        raise HTTPException(status_code=404, detail=f"Advisor session '{session_id}' not found")
    return AdvisorSessionResponse(
        id=sess.id,
        analysis_run_id=sess.analysis_run_id,
        dataset=sess.dataset,
        title=sess.title,
        created_at=sess.created_at,
        updated_at=sess.updated_at,
        messages=[_serialize_message(m) for m in sess.messages],
    )


@router.post("/sessions/{session_id}/messages", response_model=AdvisorMessageResponse)
def post_advisor_message(
    session_id: str,
    payload: AdvisorMessageCreateRequest,
    db: Session = Depends(get_db),
) -> AdvisorMessageResponse:
    try:
        msg = run_advisor_turn(db=db, session_id=session_id, question=payload.question)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    loaded = db.scalar(
        select(AdvisorMessageRecord)
        .options(selectinload(AdvisorMessageRecord.tool_calls))
        .where(AdvisorMessageRecord.id == msg.id)
    )
    assert loaded is not None
    return _serialize_message(loaded)


@router.post("/sessions/{session_id}/messages/stream")
async def stream_advisor_message(
    session_id: str,
    payload: AdvisorMessageCreateRequest,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    try:
        msg = run_advisor_turn(db=db, session_id=session_id, question=payload.question)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    loaded = db.scalar(
        select(AdvisorMessageRecord)
        .options(selectinload(AdvisorMessageRecord.tool_calls))
        .where(AdvisorMessageRecord.id == msg.id)
    )
    assert loaded is not None
    ser = _serialize_message(loaded).model_dump(mode="json")

    async def gen():
        for tc in ser["tool_calls"]:
            yield f"data: {json.dumps({'type': 'tool_call', 'tool_call': tc})}\n\n"
        yield f"data: {json.dumps({'type': 'message', 'message': ser})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
