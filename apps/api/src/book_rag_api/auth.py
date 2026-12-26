"""Who is calling: the one place where authentication plugs in.

Every route that touches user data depends on `current_owner` and filters its queries by the
owner it returns. The web app signs people in and gives the browser a short-lived token
(ADR 0006); this module verifies that token against the web app's public keys and returns the
user id. In the `development` and `test` environments a request without a token may name its
user in a dev header instead; anywhere else that header is ignored.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status

from book_rag_api.config import Settings

DEV_USER_HEADER = "X-Dev-User"
# The owner of every book that existed before owners did (migration 0004), and the default
# identity of the web app in development.
DEV_OWNER = "dev-user"
DEV_ENVIRONMENTS = ("development", "test")
MAX_OWNER_LENGTH = 200

# Fixed here, never read from the token: a token must not choose how it is checked.
ALGORITHMS = ["EdDSA"]
CLOCK_SKEW_SECONDS = 10
# A token with an unknown key id makes the API fetch the keys again (they may have rotated), but
# at most this often, so made-up key ids cannot turn into a flood of requests to the web app.
MIN_REFRESH_SECONDS = 30.0

FetchKeys = Callable[[], Awaitable[dict[str, Any]]]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"}
    )


class KeysUnavailable(Exception):
    """The web app's public keys could not be fetched, so no token can be checked."""


class TokenVerifier:
    """Checks a token's signature, issuer, audience and expiry, and returns its user id."""

    def __init__(self, *, issuer: str, audience: str, fetch_keys: FetchKeys) -> None:
        self._issuer = issuer
        self._audience = audience
        self._fetch_keys = fetch_keys
        self._keys: dict[str, jwt.PyJWK] = {}
        self._last_attempt: float | None = None
        self._lock = asyncio.Lock()

    async def user_id(self, token: str) -> str:
        """Raises `jwt.InvalidTokenError` for a bad token, `KeysUnavailable` without keys."""
        key_id = jwt.get_unverified_header(token).get("kid")
        if not isinstance(key_id, str):
            raise jwt.InvalidTokenError("the token names no key")
        claims = jwt.decode(
            token,
            await self._key(key_id),
            algorithms=ALGORITHMS,
            issuer=self._issuer,
            audience=self._audience,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
        subject: str = claims["sub"]
        if not subject.strip() or len(subject) > MAX_OWNER_LENGTH:
            raise jwt.InvalidTokenError("the token has no usable user id")
        return subject

    async def _key(self, key_id: str) -> jwt.PyJWK:
        if key_id not in self._keys:
            async with self._lock:
                if key_id not in self._keys:  # another request may have fetched it meanwhile
                    await self._refresh()
        if key_id in self._keys:
            return self._keys[key_id]
        if not self._keys:
            raise KeysUnavailable
        raise jwt.InvalidTokenError("the token is signed with an unknown key")

    async def _refresh(self) -> None:
        now = time.monotonic()
        # With no keys at all nobody can sign in, so then every request may try.
        recent = self._last_attempt is not None and now - self._last_attempt < MIN_REFRESH_SECONDS
        if self._keys and recent:
            return
        self._last_attempt = now
        try:
            keys = jwt.PyJWKSet.from_dict(await self._fetch_keys()).keys
        except (httpx.HTTPError, ValueError, jwt.PyJWTError) as error:
            raise KeysUnavailable from error
        self._keys = {key.key_id: key for key in keys if key.key_id}


def build_verifier(settings: Settings) -> TokenVerifier | None:
    """None when no sign-in is configured; then no token is accepted."""
    if not settings.auth_issuer:
        return None
    url = settings.auth_jwks_url or f"{settings.auth_issuer.rstrip('/')}/api/auth/jwks"

    async def fetch_keys() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(url)
            response.raise_for_status()
            keys: dict[str, Any] = response.json()
            return keys

    return TokenVerifier(
        issuer=settings.auth_issuer, audience=settings.auth_audience, fetch_keys=fetch_keys
    )


def resolve_dev_owner(settings: Settings, dev_user: str | None) -> str:
    """The owner named by the dev header, or a 401."""
    if settings.environment not in DEV_ENVIRONMENTS:
        raise _unauthorized("authentication is required")
    owner = (dev_user or "").strip()
    if not owner or len(owner) > MAX_OWNER_LENGTH:
        raise _unauthorized(f"sign in, or send a valid {DEV_USER_HEADER} header")
    return owner


async def current_owner(request: Request) -> str:
    authorization = request.headers.get("Authorization")
    if authorization is None:
        settings: Settings = request.app.state.settings
        return resolve_dev_owner(settings, request.headers.get(DEV_USER_HEADER))
    # A request that brings a token is judged by the token alone: a bad one never falls back
    # to the dev header.
    scheme, _, token = authorization.partition(" ")
    verifier: TokenVerifier | None = request.app.state.token_verifier
    if verifier is None or scheme.lower() != "bearer":
        raise _unauthorized("authentication is required")
    try:
        return await verifier.user_id(token.strip())
    except jwt.InvalidTokenError as error:
        raise _unauthorized("the token is invalid or has expired") from error
    except KeysUnavailable as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "sign-in cannot be checked right now"
        ) from error


Owner = Annotated[str, Depends(current_owner)]
