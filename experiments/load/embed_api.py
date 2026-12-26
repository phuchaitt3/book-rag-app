"""One way to ask three embedding servers for vectors: Ollama, llama.cpp's server and TEI (#579)."""

from typing import Any

import httpx

KINDS = ("ollama", "llamacpp", "tei")


def request(kind: str, model: str, texts: list[str]) -> tuple[str, dict[str, Any]]:
    """The path and the body that ask `kind` to embed `texts`."""
    if kind == "ollama":
        return "/api/embed", {"model": model, "input": texts}
    if kind == "llamacpp":
        return "/v1/embeddings", {"input": texts}
    if kind == "tei":
        return "/embed", {"inputs": texts, "truncate": True}
    raise ValueError(f"unknown server {kind!r}")


def vectors(kind: str, reply: Any) -> list[list[float]]:
    if kind == "ollama":
        return list(reply["embeddings"])
    if kind == "llamacpp":
        # Texts of one request can finish in any order.
        return [d["embedding"] for d in sorted(reply["data"], key=lambda d: d["index"])]
    return list(reply)


async def embed(
    client: httpx.AsyncClient, url: str, kind: str, model: str, texts: list[str]
) -> list[list[float]]:
    path, body = request(kind, model, texts)
    r = await client.post(f"{url}{path}", json=body)
    r.raise_for_status()
    found = vectors(kind, r.json())
    if len(found) != len(texts):
        raise ValueError(f"{kind} returned {len(found)} vectors for {len(texts)} texts")
    return found
