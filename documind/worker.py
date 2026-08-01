"""RQ worker entrypoint:  python -m documind.worker"""
import sys

from rq import Queue, Worker

from documind.config import get_settings
from documind.jobs import QUEUE_NAME
from documind.kv import make_redis
from documind.obs import setup_logging


def main() -> int:
    setup_logging(get_settings().log_level)
