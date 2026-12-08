"""Redis/RQ enqueue helper with safe local fallback when Redis is offline in dev/test."""
from typing import Optional

import redis
from fastapi import BackgroundTasks
from rq import Queue

from app.core.config import get_settings
from app.workers.tasks import run_analysis_task, run_processing_job


def check_redis_available() -> bool:
    settings = get_settings()
    try:
        conn = redis.from_url(settings.redis_url, socket_connect_timeout=1.0, socket_timeout=1.0)
        conn.ping()
        conn.close()
        return True
    except Exception:
        return False


def enqueue_processing_job(
    job_id: str,
    manual_parser_version_id: Optional[str] = None,
    force_rediscover: bool = False,
    background_tasks: Optional[BackgroundTasks] = None,
) -> str:
    """Dispatch job to RQ worker when Redis is available, or FastAPI BackgroundTasks in local fallback."""
    settings = get_settings()
    mode = settings.task_execution_mode.lower()

    if mode == "inline":
        run_processing_job(job_id, manual_parser_version_id, force_rediscover)
        return "inline"

    if mode in ("rq", "auto"):
        try:
            conn = redis.from_url(settings.redis_url, socket_connect_timeout=1.0)
            conn.ping()
            q = Queue(settings.rq_queue_name, connection=conn)
            q.enqueue(
                run_processing_job,
                job_id,
                manual_parser_version_id,
                force_rediscover,
                job_timeout="30m",
            )
            return "rq"
        except Exception:
            if mode == "rq" or not settings.allow_local_bg_fallback:
                raise

    if background_tasks is not None:
        background_tasks.add_task(
            run_processing_job, job_id, manual_parser_version_id, force_rediscover
        )
        return "background_tasks"

    run_processing_job(job_id, manual_parser_version_id, force_rediscover)
    return "inline"


def enqueue_analysis_run(
    analysis_run_id: str,
    background_tasks: Optional[BackgroundTasks] = None,
) -> str:
    """Dispatch Day 1 multi-agent analysis run to RQ worker or FastAPI BackgroundTasks fallback."""
    settings = get_settings()
    mode = settings.task_execution_mode.lower()

    if mode == "inline":
        run_analysis_task(analysis_run_id)
        return "inline"

    if mode in ("rq", "auto"):
        try:
            conn = redis.from_url(settings.redis_url, socket_connect_timeout=1.0)
            conn.ping()
            q = Queue(settings.rq_queue_name, connection=conn)
            q.enqueue(run_analysis_task, analysis_run_id, job_timeout="45m")
            return "rq"
        except Exception:
            if mode == "rq" or not settings.allow_local_bg_fallback:
                raise

    if background_tasks is not None:
        background_tasks.add_task(run_analysis_task, analysis_run_id)
        return "background_tasks"

    run_analysis_task(analysis_run_id)
    return "inline"
