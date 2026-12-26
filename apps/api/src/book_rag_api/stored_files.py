"""Copy the uploaded PDFs out of the file store and back, as one tar archive (#23):

    python -m book_rag_api.stored_files export > files.tar
    python -m book_rag_api.stored_files import < files.tar
    python -m book_rag_api.stored_files missing < keys.txt

`missing` prints the keys, one a line, that the store does not have. The hosted copy's backup.sh and
restore.sh call this. It goes through the store's S3 interface, not its data folder, so the store
stays in use meanwhile and the archive also fits another store or processor type.
"""

import argparse
import io
import sys
import tarfile
import time
from collections.abc import Callable, Iterable, Iterator
from typing import IO, Protocol

from botocore.exceptions import BotoCoreError, ClientError

from book_rag_api.config import Settings
from book_rag_api.storage import S3Storage


class FileStore(Protocol):
    def keys_blocking(self) -> Iterator[str]: ...

    def read_blocking(self, key: str) -> bytes: ...

    def put_blocking(self, key: str, data: bytes) -> None: ...


def export_files(store: FileStore, target: IO[bytes]) -> int:
    """One file at a time is held in memory."""
    count = 0
    with tarfile.open(fileobj=target, mode="w|") as archive:
        for key in store.keys_blocking():
            try:
                data = store.read_blocking(key)
            except ClientError as error:
                # Deleted since the keys were listed.
                if error.response["Error"]["Code"] in ("NoSuchKey", "404"):
                    continue
                raise
            entry = tarfile.TarInfo(key)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
            count += 1
    return count


def import_files(store: FileStore, source: IO[bytes]) -> int:
    count = 0
    with tarfile.open(fileobj=source, mode="r|") as archive:
        for entry in archive:
            content = archive.extractfile(entry)
            if content is None:
                raise ValueError(f"{entry.name!r} in the archive is not a file")
            store.put_blocking(entry.name, content.read())
            count += 1
    return count


def missing_files(store: FileStore, keys: Iterable[str]) -> list[str]:
    there = set(store.keys_blocking())
    return sorted({key.strip() for key in keys if key.strip()} - there)


def wait_for(ready: Callable[[], None], *, seconds: float = 60, pause: float = 1) -> None:
    """A store that was just started refuses the first calls."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return ready()
        except (BotoCoreError, ClientError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(pause)


def main() -> None:
    parser = argparse.ArgumentParser(description="Copy the uploaded PDFs out of or into the store.")
    parser.add_argument("action", choices=["export", "import", "missing"])
    action = parser.parse_args().action
    settings = Settings()
    store = S3Storage(
        endpoint_url=settings.s3_endpoint_url,
        bucket=settings.s3_bucket,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        region=settings.s3_region,
    )
    wait_for(store.ensure_bucket)
    if action == "export":
        print(f"{export_files(store, sys.stdout.buffer)} file(s) exported", file=sys.stderr)
    elif action == "import":
        print(f"{import_files(store, sys.stdin.buffer)} file(s) imported", file=sys.stderr)
    else:
        for key in missing_files(store, sys.stdin):
            print(key)


if __name__ == "__main__":
    main()
