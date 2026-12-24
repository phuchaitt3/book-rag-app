"""One lock around PDFium for the whole process.

PDFium is not thread-safe: two threads inside it at once can crash the process or corrupt a
result, even with different documents. Ingestion jobs and uploads call it from worker threads
(`asyncio.to_thread`), so every use of `pypdfium2` holds this lock (#467).

Re-entrant, because Python may close an abandoned page generator (`render_pages`) at any point,
also in a thread that already holds the lock.
"""

import threading

PDFIUM_LOCK = threading.RLock()
