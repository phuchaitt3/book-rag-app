from book_rag.providers import FallbackEmbedder
from book_rag_api.config import Settings
from book_rag_api.main import _embedder


def test_cloudflare_comes_with_the_local_model_as_stand_in() -> None:
    settings = Settings(
        _env_file=None,
        embedding_provider="cloudflare",
        cloudflare_account_id="acc",
        cloudflare_api_token="key",
    )
    assert isinstance(_embedder(settings), FallbackEmbedder)
