import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_redis
from app.api.v1.browser_auth import router, settings


@pytest.mark.parametrize(
    ("origin", "expected_status"),
    [
        ("https://legacy.example", 401),
        ("https://studio.example", 401),
        ("http://studio.example", 403),
        ("https://studio.example.evil.example", 403),
        ("https://other.example", 403),
        ("null", 403),
        (None, 403),
    ],
)
def test_browser_approval_claim_checks_configured_origins(monkeypatch, origin, expected_status):
    monkeypatch.setattr(settings, "public_base_url", "https://legacy.example")
    monkeypatch.setattr(settings, "browser_approval_additional_origins", ["https://studio.example"])
    monkeypatch.setattr(settings, "bot_token", "test-token")
    app = FastAPI()
    app.include_router(router)

    app.dependency_overrides[get_redis] = lambda: None
    headers = {"Origin": origin} if origin is not None else {}
    with TestClient(app) as client:
        response = client.post("/browser-auth/approval/claim", headers=headers)
    assert response.status_code == expected_status
