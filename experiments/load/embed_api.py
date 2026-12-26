"""One way to ask four embedding servers for vectors (#579, #23).

Ollama, llama.cpp's server, TEI, and Cloudflare Workers AI. The last one reads its key and account
from CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID, so neither stands in a command or a result.
"""

import os
from typing import Any

import httpx

KINDS = ("ollama", "llamacpp", "tei", "cloudflare")


def request(kind: str, model: str, texts: list[str]) -> tuple[str, dict[str, Any]]:
    """The path and the body that ask `kind` to embed `texts`."""
    if kind == "ollama":
        return "/api/embed", {"model": model, "input": texts}
    if kind == "llamacpp":
        return "/v1/embeddings", {"input": texts}
    if kind == "tei":
        return "/embed", {"inputs": texts, "truncate": True}
    if kind == "cloudflare":
        account = os.environ["CLOUDFLARE_ACCOUNT_ID"]
        return f"/client/v4/accounts/{account}/ai/run/{model}", {"text": texts}
    raise ValueError(f"unknown server {kind!r}")


def vectors(kind: str, reply: Any) -> list[list[float]]:
    if kind == "ollama":
        return list(reply["embeddings"])
    if kind == "llamacpp":
        # Texts of one request can finish in any order.
        return [d["embedding"] for d in sorted(reply["data"], key=lambda d: d["index"])]
    if kind == "cloudflare":
        return list(reply["result"]["data"])
    return list(reply)


async def embed(
    client: httpx.AsyncClient, url: str, kind: str, model: str, texts: list[str]
) -> list[list[float]]:
    path, body = request(kind, model, texts)
    headers = {}
    if kind == "cloudflare":
        headers["Authorization"] = f"Bearer {os.environ['CLOUDFLARE_API_TOKEN']}"
    r = await client.post(f"{url}{path}", json=body, headers=headers)
    if kind == "cloudflare" and r.is_error:
        # Not raise_for_status: its message holds the address, and with it the account.
        codes = [e.get("code") for e in r.json().get("errors", [])]
        raise RuntimeError(f"cloudflare answered {r.status_code}, error codes {codes}")
    r.raise_for_status()
    found = vectors(kind, r.json())
    if len(found) != len(texts):
        raise ValueError(f"{kind} returned {len(found)} vectors for {len(texts)} texts")
    return found
