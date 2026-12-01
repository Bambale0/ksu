from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.v1.admin_trends import (
    NamedReferenceRolloutRequest,
    web_admin_named_reference_plan,
    web_admin_named_reference_rollout,
)
from app.services.admin_commands import AdminCommandLedger
from app.services.admin_policy import AdminPolicy, AdminPolicyError
from app.services.trend_reference_rollout import rollout_revision
from app.services.trends import TrendService


def fixture():
    item = SimpleNamespace(
        id=uuid.uuid4(), title="Тренд", is_active=True,
        payload={
            "schema_version": 1, "model_id": "nano-banana-pro",
            "prompt": "Image1 персонаж",
            "preview_url": "https://cdn.example/preview.jpg",
            "input_mode": "image", "min_references": 1, "max_references": 2,
            "parameters": {"aspect_ratio": "1:1", "resolution": "1K"},
            "usage_count": 7,
        },
    )
    session = AsyncMock()
    session.get.return_value = item
    session.scalar.return_value = item
    context = SimpleNamespace(account=SimpleNamespace(id=uuid.uuid4()))
    request = Request({"type": "http", "headers": []})
    body = NamedReferenceRolloutRequest(
        revision=rollout_revision(item.title, item.payload, is_active=True),
        labels={"image_1": {"label": "Персонаж"}, "image_2": {"label": "Дополнительное фото"}},
    )
    return item, session, context, request, body


async def execute(_session, **kwargs):
    return await kwargs["operation"](), False


@pytest.mark.asyncio
async def test_plan_is_read_only_and_hides_recipe():
    item, session, context, _, _ = fixture()
    plan = await web_admin_named_reference_plan(item.id, context, session)
    assert plan["status"] == "candidate"
    assert len(plan["proposed_schema"]["slots"]) == 2
    assert "prompt" not in plan and "preview_url" not in repr(plan)
    session.commit.assert_not_awaited()
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_rollout_preserves_raw_payload_and_latest_usage(monkeypatch):
    item, session, context, request, body = fixture()
    before = dict(item.payload)
    monkeypatch.setattr(AdminPolicy, "authorize_action", Mock())
    monkeypatch.setattr(AdminCommandLedger, "execute", AsyncMock(side_effect=execute))

    async def validate(_session, *, title, payload):
        item.payload = {**item.payload, "usage_count": 8}
        return TrendService.normalize_recipe(title, payload)

    monkeypatch.setattr(TrendService, "validate_recipe", AsyncMock(side_effect=validate))
    result = await web_admin_named_reference_rollout(
        item.id, body, request, context, session, "rollout-key", "true",
    )
    assert result["status"] == "enabled"
    assert {k: v for k, v in item.payload.items() if k != "reference_schema"} == {
        **before, "usage_count": 8,
    }
    assert item.payload["reference_schema"]["slots"][0]["label"] == "Персонаж"
    assert AdminCommandLedger.execute.await_args.kwargs["action"] == "social.moderate"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rollout_rejects_concurrent_editor_change(monkeypatch):
    item, session, context, request, body = fixture()
    monkeypatch.setattr(AdminPolicy, "authorize_action", Mock())
    monkeypatch.setattr(AdminCommandLedger, "execute", AsyncMock(side_effect=execute))

    async def validate(_session, *, title, payload):
        item.payload = {**item.payload, "prompt": "New Image1"}
        return TrendService.normalize_recipe(title, payload)

    monkeypatch.setattr(TrendService, "validate_recipe", AsyncMock(side_effect=validate))
    with pytest.raises(HTTPException) as exc:
        await web_admin_named_reference_rollout(
            item.id, body, request, context, session, "rollout-key", "true",
        )
    assert exc.value.status_code == 409
    assert "reference_schema" not in item.payload
    session.commit.assert_not_awaited()
    session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_rollout_checks_policy_before_any_write(monkeypatch):
    item, session, context, request, body = fixture()
    monkeypatch.setattr(AdminPolicy, "authorize_action", Mock(side_effect=AdminPolicyError("denied")))
    ledger = AsyncMock()
    monkeypatch.setattr(AdminCommandLedger, "execute", ledger)
    with pytest.raises(HTTPException) as exc:
        await web_admin_named_reference_rollout(
            item.id, body, request, context, session, "rollout-key", None,
        )
    assert exc.value.status_code == 403
    ledger.assert_not_awaited()
    session.commit.assert_not_awaited()
