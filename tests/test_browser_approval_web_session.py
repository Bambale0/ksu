"""The chat approval proof may issue a canonical web session, never a URL credential."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, Response

from app.api.v1 import browser_auth


def _request(origin="https://roxy.example", cookie=""):
    return Request({
        "type": "http", "method": "POST", "scheme": "https",
        "path": "/api/v1/browser-auth/approval/claim-web",
        "server": ("roxy.example", 443),
        "headers": [(b"origin", origin.encode()), (b"cookie", cookie.encode())],
    })


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["https://roxy.example", "https://studio.example"])
async def test_chat_claim_issues_only_canonical_cookie(monkeypatch, origin):
    monkeypatch.setattr(browser_auth.settings, "public_base_url", "https://roxy.example")
    monkeypatch.setattr(browser_auth.settings, "bot_token", "test-token")
    monkeypatch.setattr(browser_auth.settings, "browser_approval_additional_origins", ["https://studio.example"])
    ticket, proof = "a" * 43, "b" * 43
    req = _request(origin=origin, cookie=f"{browser_auth.approval.COOKIE}={ticket}.{proof}")
    response = Response()
    transition = AsyncMock(return_value=["consumed", '{"id":42,"first_name":"QA"}', "payments"])
    monkeypatch.setattr(browser_auth.approval, "transition", transition)
    owner = uuid4()
    identity = AsyncMock(return_value=SimpleNamespace(id=owner))
    monkeypatch.setattr(browser_auth, "verified_telegram_identity", identity)
    issue = AsyncMock()
    monkeypatch.setattr(browser_auth, "issue_web_session", issue)
    session, redis = AsyncMock(), AsyncMock()
    result = await browser_auth.approval_claim_web(req, response, redis, session)
    transition.assert_awaited_once_with(redis, ticket, "claim", proof=proof)
    identity.assert_awaited_once_with(session, verified_user={"id":42,"first_name":"QA"})
    issue.assert_awaited_once_with(req, response, owner)
    assert result == {"ok": True, "web_session": True, "user_id": str(owner), "purpose": "payments"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_optional_chat_claim_carries_web_referral_after_proof(monkeypatch):
    monkeypatch.setattr(browser_auth.settings, "public_base_url", "https://roxy.example")
    monkeypatch.setattr(browser_auth.settings, "bot_token", "test-token")
    req = _request(cookie=f"{browser_auth.approval.COOKIE}={'a' * 43}.{'b' * 43}")
    transition = AsyncMock(return_value=["consumed", '{"id":42,"first_name":"QA"}', "studio"])
    monkeypatch.setattr(browser_auth.approval, "transition", transition)
    registrar = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(browser_auth, "verified_telegram_identity", registrar)
    monkeypatch.setattr(browser_auth, "issue_web_session", AsyncMock())
    referral = "refw_" + uuid4().hex
    session, redis = AsyncMock(), AsyncMock()
    result = await browser_auth.approval_claim_web(
        req, Response(), redis, session, browser_auth.WebApprovalClaim(next=f"/mini-app/?ref={referral}"),
    )
    assert result["web_session"]
    transition.assert_awaited_once_with(redis, "a" * 43, "claim", proof="b" * 43)
    registrar.assert_awaited_once_with(
        session, verified_user={"id": 42, "first_name": "QA"}, referral_code=referral,
    )


@pytest.mark.asyncio
async def test_chat_claim_rejects_replayed_proof(monkeypatch):
    monkeypatch.setattr(browser_auth.settings, "public_base_url", "https://roxy.example")
    monkeypatch.setattr(browser_auth.settings, "bot_token", "test-token")
    req = _request(cookie=f"{browser_auth.approval.COOKIE}={'a' * 43}.{'b' * 43}")
    monkeypatch.setattr(browser_auth.approval, "transition", AsyncMock(return_value=["unavailable"]))
    identity = AsyncMock()
    monkeypatch.setattr(browser_auth, "verified_telegram_identity", identity)
    with pytest.raises(HTTPException) as exc:
        await browser_auth.approval_claim_web(req, Response(), AsyncMock(), AsyncMock())
    assert exc.value.status_code == 409
    identity.assert_not_awaited()
