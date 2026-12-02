"""Regression coverage for canonical OAuth and admin-owned email issuance."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request, Response
from pydantic import ValidationError

from app.api.v1 import web_auth
from app.services.email_auth_policy import EmailAuthPolicy, configured_email_auth


def request_for(host):
    return Request({"type": "http", "method": "GET", "scheme": "https",
                    "path": "/api/v1/web-auth/config", "headers": [(b"host", host.encode())]})


@pytest.mark.asyncio
async def test_yandex_available_only_on_callback_host(monkeypatch):
    s = web_auth.settings
    monkeypatch.setattr(s, "public_base_url", "https://studio.example")
    monkeypatch.setattr(s, "web_auth_yandex_client_id", "fixture")
    monkeypatch.setattr(s, "web_auth_yandex_client_secret", "fixture")
    monkeypatch.setattr(s, "web_auth_yandex_redirect_uri", "https://studio.example/api/v1/web-auth/yandex/callback")
    for host, expected in [("studio.example", True), ("alias.example", False), ("studio.example.evil", False)]:
        result = await web_auth.web_auth_config(request_for(host), Response())
        assert result["providers"]["yandex"] is expected
    for link in (False, True):
        with pytest.raises(HTTPException) as exc:
            await web_auth.yandex_start(request_for("alias.example"), link=link, next="/mini-app/")
        assert exc.value.status_code == 403


@pytest.mark.parametrize("fields", [
    {"network_limit": 0}, {"network_limit": "15"}, {"window_seconds": 0},
    {"cooldown_seconds": 0}, {"revision": 0}, {"unknown": 1},
])
def test_email_policy_rejects_bad_values(fields):
    with pytest.raises(ValidationError):
        EmailAuthPolicy(**fields)


@pytest.mark.asyncio
async def test_email_policy_loaded_without_restart():
    session = AsyncMock()
    session.get.return_value = None
    assert (await configured_email_auth(session)).network_limit == 15
    session.get.return_value = SimpleNamespace(value={"network_limit": 2, "window_seconds": 120,
                                                       "cooldown_seconds": 90, "revision": 2})
    policy = await configured_email_auth(session)
    assert (policy.network_limit, policy.window_seconds, policy.cooldown_seconds, policy.revision) == (2,120,90,2)


@pytest.mark.asyncio
async def test_email_issuance_uses_runtime_limits(monkeypatch):
    monkeypatch.setattr(web_auth, "assert_first_party", lambda request: None)
    monkeypatch.setattr(web_auth, "_email_ready", lambda: True)
    policy = EmailAuthPolicy(network_limit=2, window_seconds=120, cooldown_seconds=90, revision=2)
    monkeypatch.setattr(web_auth, "configured_email_auth", AsyncMock(return_value=policy))
    redis = AsyncMock()
    redis.eval.return_value = 3
    monkeypatch.setattr(web_auth, "redis_from_request", lambda request: redis)
    with pytest.raises(HTTPException) as exc:
        await web_auth.request_email_code(web_auth.EmailStart(email="test@example.com"),
                                          request_for("studio.example"), AsyncMock())
    assert exc.value.status_code == 429
    assert redis.eval.await_args.args[-1] == 120
    redis.set.assert_not_awaited()

@pytest.mark.asyncio
async def test_google_available_only_on_callback_host(monkeypatch):
    s = web_auth.settings
    monkeypatch.setattr(s, "public_base_url", "https://studio.example")
    monkeypatch.setattr(s, "web_auth_google_client_id", "fixture")
    monkeypatch.setattr(s, "web_auth_google_client_secret", "fixture")
    monkeypatch.setattr(s, "web_auth_google_redirect_uri", "https://studio.example/api/v1/web-auth/google/callback")
    for host, expected in [("studio.example", True), ("alias.example", False), ("studio.example.evil", False)]:
        result = await web_auth.web_auth_config(request_for(host), Response())
        assert result["providers"]["google"] is expected
    for link in (False, True):
        with pytest.raises(HTTPException) as exc:
            await web_auth.google_start(request_for("alias.example"), link=link, next="/mini-app/")
        assert exc.value.status_code == 403


