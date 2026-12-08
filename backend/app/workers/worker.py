"""RQ worker CLI runner."""
import redis
from rq import Worker

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.services.parser_registry.seed import seed_registry


def main() -> None:
    settings = get_settings()
    settings.ensure_data_dirs()
    with get_session_factory()() as db:
        seed_registry(db)
    conn = redis.from_url(settings.redis_url)
    worker = Worker([settings.rq_queue_name], connection=conn)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    main()
