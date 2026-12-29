import io
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import font_roboto
import pytest
from alembic import command
from alembic.config import Config
from redis.asyncio import Redis
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer
from throwaway_db import (
    WordIndex,
    free_port,
    postgres,
    qdrant_container,
    qdrant_url,
    redis_container,
    redis_url,
)

from book_rag_api.db import create_engine
from book_rag_api.vector_index import COLLECTION, VectorIndex

ALEMBIC_INI = Path(__file__).parents[2] / "api" / "alembic.ini"
FONT = "Roboto"  # has Vietnamese glyphs; the base-14 fonts do not
pdfmetrics.registerFont(
    TTFont(FONT, str(Path(font_roboto.__file__).parent / "files" / "Roboto-Regular.ttf"))
)

CHAPTERS = [
    ("Chương 1", 1, "Việt Nam là một đất nước nằm ở Đông Nam Á. " * 40),
    ("1.1 Mở đầu", 2, "Người nông dân gieo hạt vào mùa xuân. " * 40),
    ("Chương 2", 1, "Sông Mê Kông chảy qua nhiều tỉnh phía nam. " * 40),
]


def make_pdf() -> bytes:
    """One chapter per page, with an outline."""
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pageSize=A4)
    for number, (title, level, body) in enumerate(CHAPTERS, start=1):
        canvas.bookmarkPage(f"b{number}")
        canvas.addOutlineEntry(title, f"b{number}", level=level - 1)
        canvas.setFont(FONT, 16)
        canvas.drawString(40, 800, title)
        canvas.setFont(FONT, 11)
        y = 770.0
        for line in simpleSplit(body, FONT, 11, 515):
            canvas.drawString(40, y, line)
            y -= 15
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


@pytest.fixture(scope="module")
def database() -> Iterator[PostgresContainer]:
    """Its port on this machine is fixed, so it stays the same when the container restarts."""
    with postgres().with_bind_ports(5432, free_port()) as container:
        config = Config(str(ALEMBIC_INI))
        config.set_main_option("sqlalchemy.url", container.get_connection_url())
        command.upgrade(config, "head")
        yield container


@pytest.fixture(scope="module")
def database_url(database: PostgresContainer) -> str:
    return database.get_connection_url()


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="module")
def broker() -> Iterator[RedisContainer]:
    with redis_container() as container:
        yield container


@pytest.fixture
async def redis(broker: RedisContainer) -> AsyncIterator[Redis]:
    """A client of an empty Redis."""
    async with Redis.from_url(redis_url(broker)) as client:
        await client.flushall()
        yield client


@pytest.fixture(scope="module")
def qdrant() -> Iterator[DockerContainer]:
    with qdrant_container() as container:
        yield container


@pytest.fixture(scope="session", autouse=True)
def no_qdrant_by_default() -> Iterator[None]:
    """The setting's own default is the port of a developer's real Qdrant. Nothing listens here."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("QDRANT_URL", "http://127.0.0.1:1")
        yield


@pytest.fixture(scope="module")
def app_qdrant(qdrant: DockerContainer) -> Iterator[str]:
    """A worker that a test of this module creates uses this Qdrant."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("QDRANT_URL", qdrant_url(qdrant))
        yield qdrant_url(qdrant)


@pytest.fixture
async def index(qdrant: DockerContainer) -> AsyncIterator[VectorIndex]:
    """An empty collection in Qdrant."""
    index = WordIndex(qdrant_url(qdrant))
    await index._client.delete_collection(COLLECTION)
    await index.ensure()
    yield index
    await index.aclose()


@pytest.fixture
def storage(tmp_path: Path) -> Path:
    (tmp_path / "book.pdf").write_bytes(make_pdf())
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf")
    return tmp_path
