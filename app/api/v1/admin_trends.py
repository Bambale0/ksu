from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.admin_deps import AdminContext, require_permission
from app.api.deps import SessionDep
from app.db.admin_models import AdminTrend
from app.services.admin_commands import AdminCommandLedger
from app.services.admin_policy import AdminPolicy, AdminPolicyError
from app.services.model_catalog import SPECS
from app.services.trends import TrendService
from app.services.trend_reference_rollout import (
    propose_named_references, reviewed_named_schema, rollout_revision,
)
from app.services.trend_workflows import TrendWorkflowService
from app.services.model_ui_contract import build_public_model_ui_schema

router = APIRouter(prefix="/admin/trends", tags=["admin-trends"])

AdminSocialDep = Annotated[
    AdminContext,
    Depends(require_permission("social.moderate")),
]


class TrendUpdateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    payload: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


def _confirmed(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "confirm", "confirmed"}


def _require_idempotency(value: str | None) -> str:
    key = str(value or "").strip()
    if not key or len(key) > 160:
        raise HTTPException(status_code=400, detail="Valid Idempotency-Key is required")
    return key


def _request_id(request: Request) -> str:
    value = str(request.headers.get("X-Request-Id") or "").strip()
    return value[:96] if value else f"web:{uuid.uuid4()}"


def _domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AdminPolicyError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


@router.get("/options")
async def web_admin_trend_options(context: AdminSocialDep) -> dict[str, Any]:
    del context
    models = [
        {**spec.public_dict(), "reference_capacity": TrendService.reference_capacity(spec), "ui_schema": build_public_model_ui_schema(spec.public_dict())}
        for spec in SPECS
        if spec.media_type in {"image", "video"}
    ]
    models.sort(key=lambda item: (str(item["media_type"]), str(item["family"]), str(item["title"])))
    return {
        "models": models,
        "input_modes": ["none", "image"],
        "limits": {"max_references": 16, "max_tags": 20},
    }


@router.patch("/{trend_id}")
async def web_admin_trend_update(
    trend_id: uuid.UUID,
    payload: TrendUpdateRequest,
    request: Request,
    context: AdminSocialDep,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    confirmation: Annotated[str | None, Header(alias="X-Admin-Confirm")] = None,
) -> dict[str, Any]:
    try:
        AdminPolicy.authorize_action(
            context.account,
            "social.moderate",
            confirmed=_confirmed(confirmation),
        )
        title = payload.title.strip()
        existing = await session.scalar(select(AdminTrend).where(AdminTrend.id == trend_id))
        if existing is None:
            raise LookupError("Trend not found")
        recipe_payload = TrendWorkflowService.merge_admin_payload(existing.payload or {}, payload.payload)
        recipe = await TrendService.validate_recipe(
            session,
            title=title,
            payload=recipe_payload,
        )

        async def operation() -> dict[str, Any]:
            item = await session.scalar(
                select(AdminTrend).where(AdminTrend.id == trend_id).with_for_update().execution_options(populate_existing=True)
            )
            if item is None:
                raise LookupError("Trend not found")
            item.title = title
            recipe["usage_count"] = max(0, int((item.payload or {}).get("usage_count", 0)))
            item.payload = recipe
            item.is_active = payload.is_active
            await session.flush()
            return TrendService.admin_view(item)

        result, replayed = await AdminCommandLedger.execute(
            session,
            idempotency_key=_require_idempotency(idempotency_key),
            admin_user_id=context.account.id,
            request_id=_request_id(request),
            action="social.moderate",
            target_id=str(trend_id),
            request_payload={
                "operation": "trend.update",
                "title": title,
                "payload": payload.payload,
                "is_active": payload.is_active,
            },
            operation=operation,
        )
        await session.commit()
        return {**result, "idempotency_replayed": replayed}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/{trend_id}/activate")
async def web_admin_trend_activate(
    trend_id: uuid.UUID,
    request: Request,
    context: AdminSocialDep,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    confirmation: Annotated[str | None, Header(alias="X-Admin-Confirm")] = None,
) -> dict[str, Any]:
    try:
        AdminPolicy.authorize_action(
            context.account,
            "social.moderate",
            confirmed=_confirmed(confirmation),
        )

        async def operation() -> dict[str, Any]:
            item = await session.scalar(
                select(AdminTrend).where(AdminTrend.id == trend_id).with_for_update()
            )
            if item is None:
                raise LookupError("Trend not found")
            item.is_active = True
            await session.flush()
            return TrendService.admin_view(item)

        result, replayed = await AdminCommandLedger.execute(
            session,
            idempotency_key=_require_idempotency(idempotency_key),
            admin_user_id=context.account.id,
            request_id=_request_id(request),
            action="social.moderate",
            target_id=str(trend_id),
            request_payload={"operation": "trend.activate"},
            operation=operation,
        )
        await session.commit()
        return {**result, "idempotency_replayed": replayed}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


class NamedReferenceLabel(BaseModel):
    label: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=240)


class NamedReferenceRolloutRequest(BaseModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    labels: dict[str, NamedReferenceLabel] = Field(min_length=1, max_length=16)


@router.get("/{trend_id}/named-reference-plan")
async def web_admin_named_reference_plan(
    trend_id: uuid.UUID, context: AdminSocialDep, session: SessionDep,
) -> dict[str, Any]:
    del context
    item = await session.get(AdminTrend, trend_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Trend not found")
    raw = item.payload or {}
    status, schema = propose_named_references(item.title, raw)
    return {
        "id": str(trend_id),
        "status": status if item.is_active else "inactive",
        "revision": rollout_revision(item.title, raw, is_active=item.is_active),
        "proposed_schema": schema if item.is_active else None,
    }


@router.post("/{trend_id}/named-reference-rollout")
async def web_admin_named_reference_rollout(
    trend_id: uuid.UUID,
    payload: NamedReferenceRolloutRequest,
    request: Request,
    context: AdminSocialDep,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    confirmation: Annotated[str | None, Header(alias="X-Admin-Confirm")] = None,
) -> dict[str, Any]:
    try:
        AdminPolicy.authorize_action(
            context.account, "social.moderate", confirmed=_confirmed(confirmation),
        )
        labels = {key: value.model_dump() for key, value in payload.labels.items()}

        def check_revision(item: AdminTrend | None) -> AdminTrend:
            if item is None:
                raise LookupError("Trend not found")
            if not item.is_active or rollout_revision(
                item.title, item.payload or {}, is_active=item.is_active,
            ) != payload.revision:
                raise HTTPException(
                    status_code=409, detail="Trend changed; refresh the named reference plan",
                )
            return item

        async def operation() -> dict[str, Any]:
            # Validate before taking the trend row lock, following the normal
            # editor's lock ordering for template media.
            snapshot = check_revision(await session.get(AdminTrend, trend_id))
            schema = reviewed_named_schema(snapshot.title, snapshot.payload or {}, labels)
            proposed = {**(snapshot.payload or {}), "reference_schema": schema}
            await TrendService.validate_recipe(session, title=snapshot.title, payload=proposed)

            item = check_revision(await session.scalar(
                select(AdminTrend).where(AdminTrend.id == trend_id)
                .with_for_update().execution_options(populate_existing=True)
            ))
            # Preserve the latest raw payload, including usage_count and
            # metadata. Only this explicitly reviewed opt-in field changes.
            item.payload = {**(item.payload or {}), "reference_schema": schema}
            await session.flush()
            return {
                "id": str(trend_id), "status": "enabled",
                "revision": rollout_revision(item.title, item.payload, is_active=item.is_active),
            }

        result, replayed = await AdminCommandLedger.execute(
            session,
            idempotency_key=_require_idempotency(idempotency_key),
            admin_user_id=context.account.id,
            request_id=_request_id(request),
            action="social.moderate",
            target_id=str(trend_id),
            request_payload={
                "operation": "trend.named_reference_rollout",
                "revision": payload.revision,
                "labels": labels,
            },
            operation=operation,
        )
        await session.commit()
        return {**result, "idempotency_replayed": replayed}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc
