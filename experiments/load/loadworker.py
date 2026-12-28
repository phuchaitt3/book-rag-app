"""The ingestion worker with a fake embedder that has latency (#227). Not part of the product."""

import logging
import os
import sys

from book_rag.providers import FakeEmbedder
from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.observability import configure_logging
from book_rag_worker.config import get_worker_settings
from book_rag_worker.worker import build_worker

if __name__ == "__main__":
    configure_logging(level=logging.INFO)
    worker = build_worker(
        get_worker_settings(),
        embedder=FakeEmbedder(EMBEDDING_DIM, batch_delay=float(os.environ["FAKE_BATCH_DELAY"])),
    )
    sys.exit(worker.start())
