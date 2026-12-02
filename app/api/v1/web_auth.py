"""Passwordless web login, Telegram identity proof and Yandex OAuth (PKCE).

All providers resolve to canonical users.id. Web sessions are first-party,
opaque, server-backed cookies. Provider collisions never merge balances.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import SessionDep
from app.api.v1.browser_auth import TelegramLoginPayload
from app.core.config import settings
from app.core.telegram_browser_auth import verify_telegram_login_widget
from app.db.models import User
from app.db.web_auth_models import WebIdentity
from app.services.email_auth_policy import configured_email_auth
from app.services.google_identity import GoogleIdentityError, exchange_google_identity
from app.services.web_identity import verified_telegram_identity, verified_web_identity
from app.services.web_referrals import registration_referral
from app.services.web_sessions import (
    assert_first_party, current_web_user_id, issue_web_session,
    redis_from_request, revoke_web_session,
)

router = APIRouter(prefix="/web-auth", tags=["web-auth"])
YANDEX_AUTH_URL = "https://oauth.yandex.ru/authorize"
YANDEX_TOKEN_URL = "https://oauth.yandex.ru/token"
YANDEX_USER_URL = "https://login.yandex.ru/info"
EMAIL_RE = re.compile(r"^[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}$", re.I)
EMAIL_TTL = 600
YANDEX_TTL = 600
GOOGLE_TTL = 600
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
logger = logging.getLogger(__name__)


def _email_ready() -> bool:
    return bool(
        settings.web_auth_email_secret and
        settings.web_auth_smtp_host and
        settings.web_auth_smtp_sender
    )


def _yandex_ready() -> bool:
    if not (settings.web_auth_yandex_client_id and settings.web_auth_yandex_client_secret
            and settings.web_auth_yandex_redirect_uri):
        return False
    redirect = urlsplit(settings.web_auth_yandex_redirect_uri)
    public = urlsplit(settings.public_base_url)
    return (
        redirect.scheme == public.scheme == "https"
        and not redirect.username and not redirect.password
        and not redirect.query and not redirect.fragment
        and bool(public.netloc)
        and redirect.netloc.lower() == public.netloc.lower()
        and redirect.path == "/api/v1/web-auth/yandex/callback"
    )


def _yandex_canonical_host(request: Request) -> bool:
    # The state cookie is host-only. Never start OAuth on a different host
    # or try to transfer an authenticated linking session between origins.
    return request.url.netloc.lower() == urlsplit(settings.web_auth_yandex_redirect_uri).netloc.lower()


def _google_ready() -> bool:
    if not (settings.web_auth_google_client_id and settings.web_auth_google_client_secret
            and settings.web_auth_google_redirect_uri):
        return False
    redirect = urlsplit(settings.web_auth_google_redirect_uri)
    public = urlsplit(settings.public_base_url)
    return (
        redirect.scheme == public.scheme == "https"
        and not redirect.username and not redirect.password
        and not redirect.query and not redirect.fragment
        and bool(public.netloc)
        and redirect.netloc.lower() == public.netloc.lower()
        and redirect.path == "/api/v1/web-auth/google/callback"
    )


def _google_canonical_host(request: Request) -> bool:
    # The state cookie is host-only. Never start OAuth on a different host
    # or try to transfer an authenticated linking session between origins.
    return request.url.netloc.lower() == urlsplit(settings.web_auth_google_redirect_uri).netloc.lower()


def _normalized_email(raw: str) -> str:
    email = str(raw or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.fullmatch(email) or ".." in email:
        raise HTTPException(422, "Некорректный адрес почты")
    return email


def _email_key(email: str) -> str:
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


def _otp_digest(email: str, otp: str) -> str:
    return hmac.new(
        settings.web_auth_email_secret.encode("utf-8"),
        f"ROXY_EMAIL_OTP:{email}:{otp}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


# These are public, existing Mini App routes; only same-origin navigation is allowed.
_RESUME_ROUTES = {
    "/mini-app", "/mini-app/account", "/mini-app/actions", "/mini-app/ai-reference",
    "/mini-app/batch", "/mini-app/creator-partnership", "/mini-app/downloads",
    "/mini-app/history-manager", "/mini-app/notifications", "/mini-app/partner-wallet",
    "/mini-app/payments", "/mini-app/pinterest-flow", "/mini-app/pinterest-repeat",
    "/mini-app/presets", "/mini-app/promocodes", "/mini-app/prompt-tools",
    "/mini-app/remix", "/mini-app/repeat", "/mini-app/settings",
    "/mini-app/subscriptions", "/mini-app/support", "/mini-app/trend",
}
_MAIN_ROUTES = {"home", "feed", "catalog", "create", "ai-chat", "history", "profile", "partners", "generation-action"}
_RESUME_PARAMS = {
    "route", "id", "token", "generation", "action", "action_context_id",
    "create_media", "startapp", "start_payload", "ref", "onboarding", "start",
    "tgWebAppStartParam", "model", "model_id", "media", "tab", "source",
    "surface", "scenario", "mode", "workflow", "provider",
}


def _target_path(raw: str | None) -> str:
    """Preserve bounded launch selectors only on known same-origin routes."""
    raw = str(raw or "")
    if len(raw) > 1000 or any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return "/mini-app/"
    if not raw.startswith("/mini-app") or "\\" in raw:
        return "/mini-app/"
    try:
        parsed = urlsplit(raw)
        pairs = parse_qsl(parsed.query, max_num_fields=40)
        params = dict(pairs)
    except ValueError:
        return "/mini-app/"
    path = parsed.path.rstrip("/")
    if parsed.scheme or parsed.netloc or parsed.fragment or path not in _RESUME_ROUTES:
        return "/mini-app/"
    if path == "/mini-app/trend":
        try:
            params["id"] = str(UUID(params.get("id", "")))
        except (ValueError, TypeError, AttributeError):
            return "/mini-app/"
    query = {}
    # Duplicate referral selectors cannot silently overwrite the first value.
    invite_fields = {"ref", "startapp", "start_payload"}
    for key in invite_fields:
        if len({value for name, value in pairs if name == key}) > 1:
            params = {name: value for name, value in params.items() if name not in invite_fields}
            break
    for key, value in params.items():
        if key not in _RESUME_PARAMS or not value or len(value) > 512:
            continue
        if key in {"startapp", "start_payload", "ref"} and len(value) > 256:
            continue
        if key == "route" and (path != "/mini-app" or value not in _MAIN_ROUTES):
            continue
        if key == "create_media" and (
            path != "/mini-app" or params.get("route") != "create" or value not in {"image", "video"}
        ):
            continue
        if key == "provider" and (
            path != "/mini-app/payments" or value not in {"card", "cryptobot"}
        ):
            continue
        query[key] = value
    return path + "/" + ("?" + urlencode(query) if query else "")


def _oauth_retry(provider: str, link_mode: bool, target: str | None) -> RedirectResponse:
    params = {"error": provider, "resume": "1"}
    if link_mode:
        params["mode"] = "link"
    # Same-tab storage restores the full route. Only public invitation fields
    # are allowed in the fallback login URL for tabs without that storage.
    parsed = urlsplit(_target_path(target))
    query = dict(parse_qsl(parsed.query))
    if parsed.path == "/mini-app/trend/" and query.get("id"):
        params["trend"] = query["id"]
    for key in ("startapp", "start_payload", "ref"):
        if key in query:
            params[key] = query[key]
    response = RedirectResponse("/login?" + urlencode(params), status_code=303)
    response.delete_cookie(
        f"roxy_{provider}_state", path=f"/api/v1/web-auth/{provider}",
        secure=settings.is_production, httponly=True, samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _mail_send_sync(email: str, otp: str) -> None:
    message = EmailMessage()
    message["From"] = settings.web_auth_smtp_sender
    message["To"] = email
    message["Subject"] = "ROXY AI STUDIO — код входа"
    message.set_content(
        f"Код входа в ROXY AI STUDIO: {otp}\n"
        "Он действителен 10 минут и используется один раз.\n"
        "Если это были не вы, проигнорируйте письмо."
    )
    port = settings.web_auth_smtp_port
    host = settings.web_auth_smtp_host
    if settings.web_auth_smtp_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=12, context=ssl.create_default_context()) as smtp:
            if settings.web_auth_smtp_username:
                smtp.login(settings.web_auth_smtp_username, settings.web_auth_smtp_password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=12) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if settings.web_auth_smtp_username:
                smtp.login(settings.web_auth_smtp_username, settings.web_auth_smtp_password)
            smtp.send_message(message)


class EmailStart(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class EmailVerify(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(pattern=r"^[0-9]{6}$")
    link: bool = False
    next: str = Field(default="/mini-app/", max_length=1000)


class TelegramVerify(BaseModel):
    telegram_auth: TelegramLoginPayload
    link: bool = False
    next: str = Field(default="/mini-app/", max_length=1000)


@router.get("/config")
async def web_auth_config(request: Request, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    return {
        "ok": True,
        "providers": {
            "telegram": bool(settings.bot_token and settings.bot_username),
            "email": _email_ready(),
            "yandex": _yandex_ready() and _yandex_canonical_host(request),
            "google": _google_ready() and _google_canonical_host(request),
        },
        "bot_username": settings.bot_username.strip().lstrip("@") if settings.bot_token else "",
    }


@router.get("/me")
async def web_auth_me(request: Request, session: SessionDep, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    user_id = await current_web_user_id(request)
    if not user_id:
        return {"authenticated": False}
    user = await session.get(User, user_id)
    if not user or not user.is_active:
        return {"authenticated": False}
    ids = (await session.scalars(
        select(WebIdentity.provider).where(WebIdentity.user_id == user.id)
    )).all()
    return {
        "authenticated": True, "user_id": str(user.id),
        "telegram_connected": user.telegram_id is not None,
        "providers": sorted(set(ids) | ({"telegram"} if user.telegram_id else set())),
        "first_name": user.first_name,
    }


@router.post("/email/request")
async def request_email_code(payload: EmailStart, request: Request, session: SessionDep) -> dict[str, object]:
    assert_first_party(request)
    if not _email_ready():
        raise HTTPException(503, "Вход по почте ещё не настроен")
    email = _normalized_email(payload.email)
    redis = redis_from_request(request)
    key = _email_key(email)
    ip = request.client.host if request.client else "unknown"
    ip_digest = hashlib.sha256(ip.encode()).hexdigest()
    try:
        policy = await configured_email_auth(session)
        per_ip = await redis.eval(
            "local n=redis.call('INCR',KEYS[1]); "
            "if n==1 then redis.call('EXPIRE',KEYS[1],tonumber(ARGV[1])) end; return n",
            1, f"roxy:email:ip:{policy.revision}:" + ip_digest, policy.window_seconds,
        )
        if int(per_ip) > policy.network_limit:
            raise HTTPException(429, "Слишком много запросов")
        admitted = await redis.set(
            "roxy:email:cooldown:" + key, "1", nx=True, ex=policy.cooldown_seconds,
        )
        if not admitted:
            raise HTTPException(429, "Запросите код немного позже")
        code = f"{secrets.randbelow(1_000_000):06d}"
        await redis.set("roxy:email:code:" + key, _otp_digest(email, code), ex=EMAIL_TTL)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Сервис входа временно недоступен") from exc

    try:
        await asyncio.to_thread(_mail_send_sync, email, code)
    except Exception as exc:
        await redis.delete("roxy:email:code:" + key)
        raise HTTPException(503, "Письмо временно не отправляется") from exc
    return {"ok": True, "message": "Проверьте почту — код действует 10 минут"}


@router.post("/email/verify")
async def verify_email(
    payload: EmailVerify, request: Request, response: Response, session: SessionDep,
) -> dict[str, object]:
    assert_first_party(request)
    if not _email_ready():
        raise HTTPException(503, "Вход по почте ещё не настроен")
    email = _normalized_email(payload.email)
    key = _email_key(email)
    redis = redis_from_request(request)
    try:
        stored = await redis.getdel("roxy:email:code:" + key)
    except Exception as exc:
        raise HTTPException(503, "Сервис входа временно недоступен") from exc
    if not stored or not hmac.compare_digest(str(stored), _otp_digest(email, payload.code)):
        raise HTTPException(401, "Код неверный или истёк")
    link_user = await current_web_user_id(request) if payload.link else None
    if payload.link and link_user is None:
        raise HTTPException(401, "Сначала войдите в аккаунт для привязки")
    user = await verified_web_identity(
        session, provider="email", subject=email, display_email=email,
        display_name=email.split("@", 1)[0], link_user_id=link_user,
        referral_code=registration_referral(_target_path(payload.next)),
    )
    await issue_web_session(request, response, user.id)
    return {"ok": True, "user_id": str(user.id), "telegram_connected": user.telegram_id is not None}


@router.post("/telegram")
async def telegram_web_login(
    payload: TelegramVerify, request: Request, response: Response, session: SessionDep,
) -> dict[str, object]:
    assert_first_party(request)
    if not settings.bot_token:
        raise HTTPException(503, "Вход через Telegram ещё не настроен")
    try:
        identity = verify_telegram_login_widget(
            payload.telegram_auth.model_dump(exclude_none=True),
            settings.bot_token,
        )
    except ValueError as exc:
        raise HTTPException(401, "Недействительное подтверждение Telegram") from exc
    link_user = await current_web_user_id(request) if payload.link else None
    if payload.link and link_user is None:
        raise HTTPException(401, "Сначала войдите в аккаунт для привязки")
    user = await verified_telegram_identity(
        session, verified_user=identity, link_user_id=link_user,
        referral_code=registration_referral(_target_path(payload.next)),
    )
    await issue_web_session(request, response, user.id)
    return {"ok": True, "user_id": str(user.id), "telegram_connected": True}


@router.get("/yandex/start")
async def yandex_start(
    request: Request,
    link: bool = Query(default=False),
    next: str = Query(default="/mini-app/", max_length=1000),
) -> RedirectResponse:
    if not _yandex_ready():
        raise HTTPException(503, "Вход через Яндекс ещё не настроен")
    if not _yandex_canonical_host(request):
        raise HTTPException(403, "Вход через Яндекс доступен на основном домене")
    owner = await current_web_user_id(request) if link else None
    if link and owner is None:
        raise HTTPException(401, "Сначала войдите в аккаунт для привязки")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    payload = json.dumps({"verifier": verifier, "link_user_id": str(owner) if owner else "",
                          "next": _target_path(next)}, separators=(",", ":"))
    try:
        await redis_from_request(request).set("roxy:yandex:state:" + state, payload, nx=True, ex=YANDEX_TTL)
    except Exception as exc:
        raise HTTPException(503, "Вход временно недоступен") from exc
    url = YANDEX_AUTH_URL + "?" + urlencode({
        "response_type": "code", "client_id": settings.web_auth_yandex_client_id,
        "redirect_uri": settings.web_auth_yandex_redirect_uri, "scope": "login:info login:email",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        "roxy_yandex_state", state, secure=settings.is_production,
        httponly=True, samesite="lax", max_age=YANDEX_TTL, path="/api/v1/web-auth/yandex",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/yandex/callback")
async def yandex_callback(
    request: Request, session: SessionDep,
    state: str = Query(default="", max_length=256),
    code: str = Query(default="", max_length=2000),
    error: str = Query(default="", max_length=100),
) -> RedirectResponse:
    if not _yandex_canonical_host(request):
        raise HTTPException(401, "OAuth callback origin verification failed")
    state_cookie = str(request.cookies.get("roxy_yandex_state") or "")
    if not state or not state_cookie or not hmac.compare_digest(state, state_cookie):
        raise HTTPException(401, "OAuth state verification failed")
    try:
        raw = await redis_from_request(request).getdel("roxy:yandex:state:" + state)
    except Exception as exc:
        raise HTTPException(503, "Вход временно недоступен") from exc
    if not raw:
        raise HTTPException(401, "OAuth state expired or already used")
    try:
        ctx = json.loads(raw)
        if error or not code or not _yandex_ready():
            return _oauth_retry("yandex", bool(ctx.get("link_user_id")), ctx.get("next"))
        if ctx.get("link_user_id"):
            active = await current_web_user_id(request)
            if not active or str(active) != ctx["link_user_id"]:
                raise HTTPException(401, "OAuth linking session expired")
        async with httpx.AsyncClient(timeout=12, follow_redirects=False) as http:
            token = await http.post(YANDEX_TOKEN_URL, data={
                "grant_type": "authorization_code", "code": code,
                "client_id": settings.web_auth_yandex_client_id,
                "client_secret": settings.web_auth_yandex_client_secret,
                "code_verifier": ctx["verifier"],
            })
            token.raise_for_status()
            access_token = token.json().get("access_token")
            if not isinstance(access_token, str) or len(access_token) < 10:
                raise ValueError("Missing token")
            profile = await http.get(YANDEX_USER_URL, headers={"Authorization": f"OAuth {access_token}"})
            profile.raise_for_status()
            identity = profile.json()
            subject = str(identity.get("id") or "")
            if not subject.isdigit():
                raise ValueError("Missing stable Yandex user id")
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(502, "Не удалось проверить вход через Яндекс") from exc
    user = await verified_web_identity(
        session, provider="yandex", subject=subject,
        display_name=str(identity.get("display_name") or identity.get("real_name") or "ROXY"),
        display_email=str(identity.get("default_email") or "") or None,
        link_user_id=UUID(ctx["link_user_id"]) if ctx.get("link_user_id") else None,
        referral_code=registration_referral(_target_path(ctx.get("next"))),
    )
    response = RedirectResponse(
        "/login?linked=1" if ctx.get("link_user_id") else _target_path(ctx.get("next")),
        status_code=303,
    )
    response.delete_cookie(
        "roxy_yandex_state", path="/api/v1/web-auth/yandex",
        secure=settings.is_production, httponly=True, samesite="lax",
    )
    await issue_web_session(request, response, user.id)
    return response


@router.get("/google/start")
async def google_start(
    request: Request,
    link: bool = Query(default=False),
    next: str = Query(default="/mini-app/", max_length=1000),
) -> RedirectResponse:
    if not _google_ready():
        raise HTTPException(503, "Вход через Google ещё не настроен")
    if not _google_canonical_host(request):
        raise HTTPException(403, "Вход через Google доступен на основном домене")
    owner = await current_web_user_id(request) if link else None
    if link and owner is None:
        raise HTTPException(401, "Сначала войдите в аккаунт для привязки")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    payload = json.dumps({"verifier": verifier, "nonce": nonce, "link_user_id": str(owner) if owner else "",
                          "next": _target_path(next)}, separators=(",", ":"))
    try:
        stored = await redis_from_request(request).set("roxy:google:state:" + state, payload, nx=True, ex=GOOGLE_TTL)
        if not stored:
            raise RuntimeError("OAuth state not stored")
    except Exception as exc:
        raise HTTPException(503, "Вход временно недоступен") from exc
    url = GOOGLE_AUTH_URL + "?" + urlencode({
        "response_type": "code", "client_id": settings.web_auth_google_client_id,
        "redirect_uri": settings.web_auth_google_redirect_uri, "scope": "openid email profile",
        "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        "roxy_google_state", state, secure=settings.is_production,
        httponly=True, samesite="lax", max_age=GOOGLE_TTL, path="/api/v1/web-auth/google",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/google/callback")
async def google_callback(
    request: Request, session: SessionDep,
    state: str = Query(default="", max_length=256),
    code: str = Query(default="", max_length=2000),
    error: str = Query(default="", max_length=100),
) -> RedirectResponse:
    if not _google_canonical_host(request):
        raise HTTPException(401, "OAuth callback origin verification failed")
    state_cookie = str(request.cookies.get("roxy_google_state") or "")
    if not state or not state_cookie or not hmac.compare_digest(state, state_cookie):
        raise HTTPException(401, "OAuth state verification failed")
    try:
        raw = await redis_from_request(request).getdel("roxy:google:state:" + state)
    except Exception as exc:
        raise HTTPException(503, "Вход временно недоступен") from exc
    if not raw:
        raise HTTPException(401, "OAuth state expired or already used")
    try:
        ctx = json.loads(raw)
        if error or not code or not _google_ready():
            return _oauth_retry("google", bool(ctx.get("link_user_id")), ctx.get("next"))
        if ctx.get("link_user_id"):
            active = await current_web_user_id(request)
            if not active or str(active) != ctx["link_user_id"]:
                raise HTTPException(401, "OAuth linking session expired")
        identity = await exchange_google_identity(
            code=code, verifier=ctx["verifier"], nonce=ctx["nonce"],
            client_id=settings.web_auth_google_client_id,
            client_secret=settings.web_auth_google_client_secret,
            redirect_uri=settings.web_auth_google_redirect_uri,
        )
    except HTTPException:
        raise
    except (GoogleIdentityError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(502, "Не удалось проверить вход через Google") from None
    link_owner = UUID(ctx["link_user_id"]) if ctx.get("link_user_id") else None
    try:
        user = await verified_web_identity(
            session, provider="google", subject=identity.subject,
            display_name=identity.display_name, display_email=identity.display_email,
            link_user_id=link_owner,
            referral_code=registration_referral(_target_path(ctx.get("next"))),
        )
    except HTTPException as exc:
        if link_owner:
            logger.warning(
                "web_identity_link actor=%s account=%s provider=google outcome=denied status=%s request_id=%s",
                link_owner, link_owner, exc.status_code, getattr(request.state, "request_id", ""),
            )
        raise
    if link_owner:
        logger.info(
            "web_identity_link actor=%s account=%s provider=google outcome=success request_id=%s",
            link_owner, user.id, getattr(request.state, "request_id", ""),
        )
    response = RedirectResponse(
        "/login?linked=1" if ctx.get("link_user_id") else _target_path(ctx.get("next")),
        status_code=303,
    )
    response.delete_cookie(
        "roxy_google_state", path="/api/v1/web-auth/google",
        secure=settings.is_production, httponly=True, samesite="lax",
    )
    await issue_web_session(request, response, user.id)
    return response


@router.post("/logout")
async def web_logout(request: Request, response: Response) -> dict[str, bool]:
    assert_first_party(request)
    await revoke_web_session(request, response)
    return {"ok": True}
