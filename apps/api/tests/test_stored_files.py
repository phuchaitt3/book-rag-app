"""The archive of uploaded PDFs that a backup holds (stored_files.py). The whole way, with a real
store: .github/workflows/hosted-check.yml."""

import io
import tarfile
from collections.abc import Iterator

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from book_rag_api.stored_files import export_files, import_files, missing_files, wait_for


class MemoryStore:
    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects = objects or {}
        self.deleted_meanwhile: list[str] = []
        self.error = "NoSuchKey"

    def keys_blocking(self) -> Iterator[str]:
        yield from [*self.objects, *self.deleted_meanwhile]

    def read_blocking(self, key: str) -> bytes:
        if key not in self.objects:
            raise ClientError({"Error": {"Code": self.error, "Message": ""}}, "GetObject")
        return self.objects[key]

    def put_blocking(self, key: str, data: bytes) -> None:
        self.objects[key] = data


FILES = {"books/a/original.pdf": b"%PDF-a" * 5000, "books/b/original.pdf": b"%PDF-b"}


def exported(store: MemoryStore) -> io.BytesIO:
    archive = io.BytesIO()
    export_files(store, archive)
    archive.seek(0)
    return archive


def test_files_come_back_unchanged() -> None:
    target = MemoryStore()
    assert import_files(target, exported(MemoryStore(dict(FILES)))) == 2
    assert target.objects == FILES


def test_a_file_deleted_during_the_backup_is_left_out() -> None:
    store = MemoryStore(dict(FILES))
    store.deleted_meanwhile = ["books/gone/original.pdf"]
    assert export_files(store, io.BytesIO()) == 2


def test_a_file_that_cannot_be_read_fails_the_backup() -> None:
    store = MemoryStore(dict(FILES))
    store.deleted_meanwhile = ["books/broken/original.pdf"]
    store.error = "InternalError"
    with pytest.raises(ClientError):
        export_files(store, io.BytesIO())


def test_a_cut_off_archive_is_refused() -> None:
    cut = io.BytesIO(exported(MemoryStore(dict(FILES))).getvalue()[:20_000])
    with pytest.raises(tarfile.ReadError):
        import_files(MemoryStore(), cut)


def test_an_entry_that_is_no_file_is_refused() -> None:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        folder = tarfile.TarInfo("books")
        folder.type = tarfile.DIRTYPE
        tar.addfile(folder)
    archive.seek(0)
    with pytest.raises(ValueError, match="not a file"):
        import_files(MemoryStore(), archive)


def test_missing_files_are_named() -> None:
    keys = ["books/a/original.pdf\n", "books/c/original.pdf\n", "\n"]
    assert missing_files(MemoryStore(dict(FILES)), keys) == ["books/c/original.pdf"]


def test_waits_for_a_store_that_is_starting() -> None:
    calls = []

    def ready() -> None:
        calls.append(1)
        if len(calls) < 3:
            raise EndpointConnectionError(endpoint_url="http://s3")

    wait_for(ready, pause=0)
    assert len(calls) == 3
    with pytest.raises(EndpointConnectionError):
        calls.clear()
        wait_for(ready, seconds=0, pause=0)
