"""The stand-in for the hosted embedder shows at `/metrics` (ADR 0021). Needs Docker (Redis)."""

from typing import Literal

from httpx import ASGITransport, AsyncClient
from test_books import FakeStorage
from test_metrics import sample
from throwaway_db import free_port, redis_container, redis_url

from book_rag.providers import FakeEmbedder, FakeLLM
from book_rag_api.config import Settings
from book_rag_api.main import create_app
from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.stand_in import stand_in_report

NAME = "hosted_embedder_failures_in_a_row"


async def metrics_text(url: str, provider: Literal["cloudflare", "ollama"] = "cloudflare") -> str:
    settings = Settings(
        _env_file=None,
        embedding_provider=provider,
        cloudflare_account_id="acc",
        cloudflare_api_token="key",
        redis_url=url,
    )
    app = create_app(
        settings, storage=FakeStorage(), llm=FakeLLM(), embedder=FakeEmbedder(EMBEDDING_DIM)
    )
    transport = ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        return (await client.get("/metrics")).text


async def test_metrics_count_the_failures_of_all_processes_until_a_request_works() -> None:
    with redis_container() as container:
        url = redis_url(container)
        api, worker = stand_in_report(url), stand_in_report(url)
        assert api is not None
        assert worker is not None
        assert sample(await metrics_text(url), NAME) == 0
        await api(False)
        await worker(False)
        assert sample(await metrics_text(url), NAME) == 2
        assert NAME not in await metrics_text(url, "ollama")  # no hosted one, so nothing to say
        await api(True)
        assert sample(await metrics_text(url), NAME) == 0


async def test_with_redis_away_a_report_raises_nothing_and_the_metric_is_left_out() -> None:
    away = f"redis://127.0.0.1:{free_port()}/0"
    report = stand_in_report(away)
    assert report is not None
    await report(False)  # the question goes on
    assert NAME not in await metrics_text(away)  # a 0 would say that all is well
    assert stand_in_report(None) is None
