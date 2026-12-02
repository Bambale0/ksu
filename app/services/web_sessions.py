"""First-party web sessions; no synthetic Telegram initData or JWT in browser storage."""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from redis.asyncio import Redis

from app.core.config import settings

COOKIE = "roxy_web_session"
SESSION_TTL = 7 * 24 * 60 * 60
SESSION_PREFIX = "roxy:web-session:"


def _valid_token(token: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{38,256}", token))


def token_key(token: str) -> str:
    return SESSION_PREFIX + hashlib.sha256(token.encode("ascii")).hexdigest()


def _exact_origin(value: str, *, https_only: bool) -> str | None:
    """Parse only complete origins, without wildcards, credentials or paths."""
    try:
        parsed = urlsplit(value)
        valid_port = parsed.port is None or 0 < parsed.port <= 65535
    except ValueError:
        return None
    if (
        parsed.scheme not in ({"https"} if https_only else {"https", "http"})
        or not parsed.hostname
        or value != f"{parsed.scheme}://{parsed.netloc}"
        or any(char in parsed.netloc for char in ("@", "*", "\\"))
        or any(char.isspace() or ord(char) < 32 for char in value)
        or not valid_port
    ):
        return None
    return value


def configured_first_party_origins() -> set[str]:
    """One explicit origin policy for approval and authenticated web writes."""
    origins: set[str] = set()
    try:
        parsed = urlsplit(settings.public_base_url)
        primary = _exact_origin(
            f"{parsed.scheme}://{parsed.netloc}", https_only=settings.is_production,
        )
        if primary:
            origins.add(primary)
    except ValueError:
        pass
    for value in settings.browser_approval_additional_origins:
        origin = _exact_origin(value, https_only=True)
        if origin:
            origins.add(origin)
    return origins


def assert_first_party(request: Request) -> None:
    """Reject cookie mutations outside an explicitly allowed first-party origin."""
    allowed = configured_first_party_origins()
    # Local development can run without a configured public base URL.
    # Production never derives trust from an attacker-controlled Host header.
    if not settings.is_production and not settings.public_base_url:
        local = _exact_origin(
            f"{request.url.scheme}://{request.headers.get('host', '')}", https_only=False,
        )
        if local:
            allowed.add(local)
    if request.headers.get("origin") not in allowed:
        raise HTTPException(403, "Origin verification failed")


def redis_from_request(request: Request) -> Redis:
    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        raise HTTPException(503, "Authentication storage unavailable")
    return redis


async def current_web_user_id(request: Request) -> uuid.UUID | None:
    token = str(request.cookies.get(COOKIE) or "")
    if not _valid_token(token):
        return None
    try:
        raw = await redis_from_request(request).get(token_key(token))
        return uuid.UUID(raw.decode("ascii") if isinstance(raw, bytes) else str(raw)) if raw else None
    except HTTPException:
        raise
    except (ValueError, TypeError):
        return None
    except Exception as exc:
        raise HTTPException(503, "Authentication storage unavailable") from exc


async def issue_web_session(request: Request, response: Response, user_id: uuid.UUID) -> None:
    redis = redis_from_request(request)
    prior_token = str(request.cookies.get(COOKIE) or "")
    token = secrets.token_urlsafe(48)
    try:
        await redis.set(token_key(token), str(user_id), ex=SESSION_TTL)
        if _valid_token(prior_token):
            await redis.delete(token_key(prior_token))
    except Exception as exc:
        raise HTTPException(503, "Authentication storage unavailable") from exc
    response.set_cookie(
        COOKIE, token, httponly=True, secure=settings.is_production,
        samesite="lax", max_age=SESSION_TTL, path="/",
    )
    response.headers["Cache-Control"] = "no-store"


async def revoke_web_session(request: Request, response: Response) -> None:
    token = str(request.cookies.get(COOKIE) or "")
    if _valid_token(token):
        try:
            await redis_from_request(request).delete(token_key(token))
        except Exception as exc:
            raise HTTPException(503, "Authentication storage unavailable") from exc
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=settings.is_production, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
