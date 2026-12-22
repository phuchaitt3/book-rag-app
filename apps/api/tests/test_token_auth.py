"""Tokens from the web app's sign-in (ADR 0006). No database and no web app: a local key signs."""

import json
import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from book_rag_api.auth import DEV_USER_HEADER, Owner, TokenVerifier, build_verifier
from book_rag_api.config import Settings
from book_rag_api.main import create_app

ISSUER = "https://books.example"
AUDIENCE = "book-rag-api"
KEY = Ed25519PrivateKey.generate()
OTHER_KEY = Ed25519PrivateKey.generate()


def _jwk(key: Ed25519PrivateKey, kid: str) -> dict[str, Any]:
    public: dict[str, Any] = json.loads(jwt.algorithms.OKPAlgorithm.to_jwk(key.public_key()))
    return {**public, "kid": kid, "alg": "EdDSA"}


def _token(key: Any = KEY, kid: str | None = "k1", algorithm: str = "EdDSA", **claims: Any) -> str:
    now = int(time.time())
    payload = {"sub": "user-1", "iss": ISSUER, "aud": AUDIENCE, "iat": now, "exp": now + 900}
    payload = {k: v for k, v in {**payload, **claims}.items() if v is not None}
    return jwt.encode(payload, key, algorithm=algorithm, headers={"kid": kid} if kid else None)


class Keys:
    """The web app's key endpoint, counting how often it is asked."""

    def __init__(self, *keys: dict[str, Any]) -> None:
        self.keys = list(keys)
        self.calls = 0
        self.down = False

    async def __call__(self) -> dict[str, Any]:
        self.calls += 1
        if self.down:
            raise httpx.ConnectError("down")
        return {"keys": self.keys}


def _app(keys: Keys, environment: str = "production") -> FastAPI:
    app = create_app(
        Settings(database_url="postgresql+asyncpg://x:x@127.0.0.1:1/x", environment=environment)
    )
    app.state.token_verifier = TokenVerifier(issuer=ISSUER, audience=AUDIENCE, fetch_keys=keys)

    @app.get("/whoami")
    async def whoami(owner: Owner) -> str:
        return owner

    return app


async def _whoami(app: FastAPI, token: str | None, **headers: str) -> httpx.Response:
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get("/whoami", headers=headers)


async def test_a_valid_token_names_its_user_and_the_keys_are_fetched_once() -> None:
    keys = Keys(_jwk(KEY, "k1"))
    app = _app(keys)
    for user in ("user-1", "user-2"):
        response = await _whoami(app, _token(sub=user))
        assert (response.status_code, response.json()) == (200, user)
    assert keys.calls == 1


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(_token(OTHER_KEY), id="signed by someone else"),
        pytest.param(_token(exp=int(time.time()) - 60), id="expired"),
        pytest.param(_token(iss="https://evil.example"), id="another issuer"),
        pytest.param(_token(aud="another-app"), id="for another app"),
        pytest.param(_token(exp=None), id="never expires"),
        pytest.param(_token(sub=None), id="no user"),
        pytest.param(_token(sub="  "), id="blank user"),
        pytest.param(_token(kid=None), id="no key id"),
        pytest.param(_token("x" * 32, algorithm="HS256"), id="another algorithm"),
        pytest.param(_token(None, algorithm="none"), id="unsigned"),
        pytest.param("not-a-token", id="garbage"),
        pytest.param("", id="empty"),
    ],
)
@pytest.mark.parametrize("environment", ["production", "development"])
async def test_a_bad_token_is_refused_even_with_the_dev_header(
    token: str, environment: str
) -> None:
    app = _app(Keys(_jwk(KEY, "k1")), environment)
    response = await _whoami(app, token, **{DEV_USER_HEADER: "user-1"})
    assert response.status_code == 401


async def test_the_dev_header_works_in_development_only() -> None:
    header = {DEV_USER_HEADER: "someone"}
    keys = Keys(_jwk(KEY, "k1"))
    assert (await _whoami(_app(keys, "development"), None, **header)).json() == "someone"
    assert (await _whoami(_app(keys, "production"), None, **header)).status_code == 401


async def test_a_new_key_is_picked_up_but_made_up_key_ids_do_not_flood_the_web_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keys = Keys(_jwk(KEY, "k1"))
    app = _app(keys)
    assert (await _whoami(app, _token())).status_code == 200
    for n in range(5):
        assert (await _whoami(app, _token(kid=f"made-up-{n}"))).status_code == 401
    assert keys.calls == 1
    keys.keys.append(_jwk(OTHER_KEY, "k2"))
    monkeypatch.setattr("book_rag_api.auth.MIN_REFRESH_SECONDS", 0.0)
    assert (await _whoami(app, _token(OTHER_KEY, "k2"))).status_code == 200


async def test_503_while_the_keys_cannot_be_fetched_then_it_recovers() -> None:
    keys = Keys(_jwk(KEY, "k1"))
    keys.down = True
    app = _app(keys)
    assert (await _whoami(app, _token())).status_code == 503
    keys.down = False
    assert (await _whoami(app, _token())).status_code == 200
    keys.down = True  # known keys keep working while the web app is down
    assert (await _whoami(app, _token())).status_code == 200


def test_without_an_issuer_there_is_no_verifier() -> None:
    assert build_verifier(Settings(auth_issuer=None)) is None
    assert build_verifier(Settings(auth_issuer=ISSUER)) is not None
