"""Cookie mutations and Telegram approval must share the same explicit origin policy."""
import pytest
from fastapi import HTTPException, Request

from app.core.config import settings
from app.services.web_sessions import assert_first_party
from app.api.v1.browser_auth import _approval_origin


@pytest.mark.parametrize("origin, allowed", [
    ("https://roxy.example", True),
    ("https://studio.example", True),
    ("http://studio.example", False),
    ("https://studio.example.evil.example", False),
    ("https://roxy.example/path", False),
    ("https://roxy.example?x=1", False),
    ("https://roxy.example@evil.example", False),
    ("https://evil.example", False),
    ("https://[", False),
    ("null", False),
    (None, False),
])
def test_configured_origins_protect_cookie_and_approval(monkeypatch, origin, allowed):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "public_base_url", "https://roxy.example")
    monkeypatch.setattr(settings, "browser_approval_additional_origins", [
        "https://studio.example", "https://bad.example/path", "http://insecure.example",
    ])
    headers = [(b"host", b"roxy.example")]
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    request = Request({"type": "http", "method": "POST", "scheme": "https",
                       "path": "/api/v1/generations", "headers": headers})
    for guard in (assert_first_party, _approval_origin):
        if allowed:
            guard(request)
        else:
            with pytest.raises(HTTPException) as exc:
                guard(request)
            assert exc.value.status_code == 403
