"""`python -m book_rag_worker`: take ingestion jobs until stopped."""

import logging
import sys

from book_rag_api.observability import configure_logging
from book_rag_worker.config import get_worker_settings
from book_rag_worker.worker import build_worker


def main() -> None:
    configure_logging(level=logging.INFO)
    sys.exit(build_worker(get_worker_settings()).start())


if __name__ == "__main__":
    main()
