"""RQ worker entrypoint:  python -m documind.worker"""
import sys

from rq import Queue, Worker

from documind.config import get_settings
from documind.jobs import QUEUE_NAME
from documind.kv import make_redis
from documind.obs import setup_logging


def main() -> int:
    setup_logging(get_settings().log_level)
    conn = make_redis(decode_responses=False)
    if conn is None:
        print("REDIS_URL is not set; nothing to consume.", file=sys.stderr)
        return 1
    # jobs.enqueue() uses delayed Retry intervals, which require the RQ scheduler.
    Worker([Queue(QUEUE_NAME, connection=conn)], connection=conn).work(with_scheduler=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
