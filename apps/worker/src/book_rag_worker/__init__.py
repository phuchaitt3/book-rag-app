"""Ingestion worker."""

import os
import sys

# Celery reads this when it is first imported, so it is set before any other module of the package.
# With it a stop (SIGTERM) gives the running book `shutdown_timeout` seconds and then returns it to
# the queue; without it a stop waits for the book without a limit.
# Windows has no SIGQUIT: Celery would not even import there.
if sys.platform != "win32":
    os.environ.setdefault("REMAP_SIGTERM", "SIGQUIT")
