"""Agent observability tracer persisting agent executions, tool calls, and SSE events."""
import json
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

_DB_WRITE_LOCK = threading.Lock()

import redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.llm.sanitizer import redact_sensitive_line
from app.models.analysis import (
    AgentExecutionTrace,
    AgentTask,
    AgentToolCall,
    AnalysisRun,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def sanitize_args(obj: Any, max_str: int = 240) -> Any:
    """Recursively sanitize and truncate tool arguments so no raw secret or large CSV enters traces."""
    if obj is None:
        return None
    if isinstance(obj, str):
        return redact_sensitive_line(obj, max_chars=max_str)
    if isinstance(obj, (int, float, bool)):
        return obj
    if isinstance(obj, list):
        return [sanitize_args(v, max_str=max_str) for v in obj[:15]]
    if isinstance(obj, dict):
        return {
            str(k): (
                "<REDACTED>"
                if any(s in str(k).lower() for s in ("api_key", "password", "secret", "token"))
                else sanitize_args(v, max_str=max_str)
            )
            for k, v in list(obj.items())[:25]
        }
    return str(obj)[:max_str]


def publish_analysis_event(analysis_run_id: str, payload: Dict[str, Any]) -> None:
    """Best-effort Redis pub/sub push for real-time agent orchestration UI."""
    settings = get_settings()
    try:
        r = redis.from_url(settings.redis_url, socket_connect_timeout=0.3, socket_timeout=0.3)
        r.publish(f"logpulse:analysis:{analysis_run_id}", json.dumps(payload, default=str))
        r.close()
    except Exception:
        pass


class AgentTracer:
    """Persists real-time observable agent decisions, parallel steps, tool calls, and timings."""

    def __init__(self, db: Session, analysis_run_id: str):
        self.db = db
        self.analysis_run_id = analysis_run_id

    def _safe_commit(self) -> None:
        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            with _DB_WRITE_LOCK:
                self.db.commit()
        else:
            self.db.commit()

    def update_run_phase(self, status: str, phase: str, progress: float) -> None:
        run = self.db.scalar(select(AnalysisRun).where(AnalysisRun.id == self.analysis_run_id))
        if run:
            run.status = status
            run.current_phase = phase
            run.progress = round(progress, 2)
            self._safe_commit()
            publish_analysis_event(
                self.analysis_run_id,
                {
                    "type": "run_status",
                    "analysis_run_id": self.analysis_run_id,
                    "status": status,
                    "current_phase": phase,
                    "progress": run.progress,
                },
            )

    def check_cancelled(self) -> bool:
        run = self.db.scalar(select(AnalysisRun).where(AnalysisRun.id == self.analysis_run_id))
        return bool(run and run.cancel_requested)

    def start_agent_execution(
        self,
        agent_name: str,
        task_type: str,
        parent_task: Optional[str] = None,
        parallel_group: Optional[str] = None,
        attempt_number: int = 1,
        input_summary: Optional[Dict[str, Any]] = None,
    ) -> AgentExecutionTrace:
        now = _utcnow()
        task = AgentTask(
            analysis_run_id=self.analysis_run_id,
            agent_name=agent_name,
            task_type=task_type,
            status="running",
            parallel_group=parallel_group,
            attempt_number=attempt_number,
            input_summary=sanitize_args(input_summary or {}),
            started_at=now,
        )
        self.db.add(task)
        self.db.flush()

        trace = AgentExecutionTrace(
            analysis_run_id=self.analysis_run_id,
            agent_task_id=task.id,
            agent_name=agent_name,
            execution_id=uuid.uuid4().hex[:12],
            parent_task=parent_task,
            parallel_group=parallel_group,
            status="running",
            retry_attempt=max(0, attempt_number - 1),
            started_at=now,
        )
        self.db.add(trace)
        self._safe_commit()
        self.db.refresh(trace)

        publish_analysis_event(
            self.analysis_run_id,
            {
                "type": "agent_started",
                "trace_id": trace.id,
                "agent_name": agent_name,
                "task_type": task_type,
                "parallel_group": parallel_group,
                "attempt_number": attempt_number,
            },
        )
        return trace

    def finish_agent_execution(
        self,
        trace: AgentExecutionTrace,
        status: str,
        decision_summary: str,
        routing_decision: Optional[Dict[str, Any]] = None,
        findings_produced: int = 0,
        evidence_requested: Optional[List[Any]] = None,
        validation_result: Optional[Dict[str, Any]] = None,
        llm_model: Optional[str] = None,
        prompt_tokens: Optional[int] = None,
        completion_tokens: Optional[int] = None,
        total_tokens: Optional[int] = None,
        output_summary: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = _utcnow()
        started = trace.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        latency_ms = round((now - started).total_seconds() * 1000.0, 2)

        trace.status = status
        trace.decision_summary = decision_summary
        trace.routing_decision = sanitize_args(routing_decision or {})
        trace.findings_produced = findings_produced
        trace.evidence_requested = sanitize_args(evidence_requested or [])
        trace.validation_result = sanitize_args(validation_result or {})
        trace.llm_model = llm_model
        trace.prompt_tokens = prompt_tokens
        trace.completion_tokens = completion_tokens
        trace.total_tokens = total_tokens
        trace.latency_ms = latency_ms
        trace.completed_at = now

        if trace.agent_task_id:
            task = self.db.scalar(select(AgentTask).where(AgentTask.id == trace.agent_task_id))
            if task:
                task.status = status
                task.findings_count = findings_produced
                task.output_summary = sanitize_args(output_summary or {"summary": decision_summary})
                task.duration_ms = latency_ms
                task.completed_at = now

        self._safe_commit()

        event_dict = {
            "id": trace.id,
            "agent_name": trace.agent_name,
            "execution_id": trace.execution_id,
            "parent_task": trace.parent_task,
            "parallel_group": trace.parallel_group,
            "status": trace.status,
            "decision_summary": trace.decision_summary,
            "routing_decision": trace.routing_decision,
            "findings_produced": trace.findings_produced,
            "evidence_requested": trace.evidence_requested,
            "validation_result": trace.validation_result,
            "retry_attempt": trace.retry_attempt,
            "llm_model": trace.llm_model,
            "total_tokens": trace.total_tokens,
            "latency_ms": trace.latency_ms,
            "started_at": trace.started_at.isoformat(),
            "completed_at": now.isoformat(),
        }
        publish_analysis_event(
            self.analysis_run_id,
            {"type": "agent_finished", **event_dict},
        )
        return event_dict

    def record_tool_call(
        self,
        trace_id: Optional[str],
        agent_name: str,
        tool_name: str,
        args: Dict[str, Any],
        output_summary: Dict[str, Any],
        status: str,
        latency_ms: float,
    ) -> AgentToolCall:
        tc = AgentToolCall(
            analysis_run_id=self.analysis_run_id,
            trace_id=trace_id,
            agent_name=agent_name,
            tool_name=tool_name,
            sanitized_args=sanitize_args(args),
            output_summary=sanitize_args(output_summary, max_str=300),
            status=status,
            latency_ms=round(latency_ms, 2),
        )
        self.db.add(tc)
        run = self.db.scalar(select(AnalysisRun).where(AnalysisRun.id == self.analysis_run_id))
        if run:
            run.tool_call_count += 1
        self._safe_commit()
        publish_analysis_event(
            self.analysis_run_id,
            {
                "type": "tool_call",
                "trace_id": trace_id,
                "agent_name": agent_name,
                "tool_name": tool_name,
                "status": status,
                "latency_ms": tc.latency_ms,
                "output_summary": tc.output_summary,
            },
        )
        return tc

    @contextmanager
    def traced_tool(
        self,
        trace_id: Optional[str],
        agent_name: str,
        tool_name: str,
        args: Dict[str, Any],
    ) -> Iterator[Dict[str, Any]]:
        """Context manager timing and logging a single tool execution."""
        t0 = time.perf_counter()
        result_box: Dict[str, Any] = {"output": {}, "status": "success"}
        try:
            yield result_box
        except Exception as exc:
            result_box["status"] = "failed"
            result_box["output"] = {"error": str(exc)[:300]}
            raise
        finally:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            self.record_tool_call(
                trace_id=trace_id,
                agent_name=agent_name,
                tool_name=tool_name,
                args=args,
                output_summary=result_box.get("output", {}),
                status=result_box.get("status", "success"),
                latency_ms=latency_ms,
            )
