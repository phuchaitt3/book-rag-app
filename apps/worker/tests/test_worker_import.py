import subprocess
import sys


def test_the_worker_program_can_be_imported() -> None:
    """In a process of its own, because Celery reads the stop signal once, at its first import. On
    Windows this failed: the signal that the package names does not exist there."""
    code = "import book_rag_worker, celery.apps.worker"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
