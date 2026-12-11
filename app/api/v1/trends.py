from __future__ import annotations

import uuid
import logging
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select

from app.api.deps import CurrentUserDep, RedisDep, SessionDep
from app.core.config import settings
from app.db.admin_models import AdminTrend
from app.db.models import AdminAccount
from app.services.admin_commands import AdminCommandLedger
from app.services.admin_policy import AdminPolicy, AdminPolicyError
from app.services.billing_access import BillingAccessService
from app.services.credits import InternalCreditService
from app.services.feed_links import bot_start_link, trend_payload
from app.services.model_catalog import InvalidModelParametersError, SPECS, UnknownModelError
from app.services.reference_previews import ReferencePreviewService
from app.services.reference_static import ReferenceStaticStorage
from app.services.seedance25_contract import SEEDANCE25_MAX_VIDEO_REFS
from app.services.trend_collections import TrendCollectionService
from app.services.trend_workflows import TrendWorkflowConflict, TrendWorkflowService
from app.services.model_ui_contract import build_public_model_ui_schema
from app.services.trends import TrendRecipeError, TrendService
from app.services.wallet import InsufficientBalanceError
from app.services.web_referrals import web_referral_code
from app.services.web_sessions import configured_first_party_origins

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/trends", tags=["trends"])


class TrendReferenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot_id: str = Field(min_length=1, max_length=32)
    kind: Literal["image", "video"]
    url: str = Field(min_length=1, max_length=4096)


class RunTrendRequest(BaseModel):
    reference_inputs: list[TrendReferenceInput] | None = Field(default=None, max_length=16)
    video_reference_urls: list[str] = Field(default_factory=list, max_length=SEEDANCE25_MAX_VIDEO_REFS)
    reference_urls: list[str] = Field(default_factory=list, max_length=16)
    user_values: dict[str, str] = Field(default_factory=dict, max_length=6)
    resolution: str | None = Field(default=None, max_length=32)
    aspect_ratio: str | None = Field(default=None, max_length=16)
    quoted_cost_rox: Decimal | None = Field(default=None, ge=0, decimal_places=2)


class TrendWorkflowRequest(BaseModel):
    # The selected model and workflow recipe enforce image limits.
    # Scalar placeholders are bounded by the recipe, not an arbitrary field count.
    reference_urls: list[str] = Field(default_factory=list)
    image_inputs: list[dict[str, str]] | None = Field(default=None)
    values: dict[str, Any] = Field(default_factory=dict)
    resolution: str | None = Field(default=None, max_length=32)
    aspect_ratio: str | None = Field(default=None, max_length=16)


class TrendWorkflowStepRequest(TrendWorkflowRequest):
    media_asset_id: uuid.UUID | None = None
    quoted_cost_rox: Decimal | None = Field(
        default=None,
        ge=0,
        decimal_places=2,
        description="Server quote echoed from the quote endpoint; required before billing.",
    )
    retry: bool = Field(
        default=False,
        description=(
            "Explicitly pay for a new photo attempt. Send with a new Idempotency-Key; "
            "the previous generation and media remain in attempt history."
        ),
    )


class InlineTrendWriteRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    payload: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


def _domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AdminPolicyError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, InsufficientBalanceError):
        return HTTPException(status_code=409, detail="Insufficient credits", headers={"X-Trend-Failure-Code": "insufficient_credits"})
    if isinstance(exc, TrendWorkflowConflict):
        return HTTPException(status_code=409, detail=str(exc), headers={"X-Trend-Failure-Code": "workflow_conflict"})
    if isinstance(exc, (TrendRecipeError, UnknownModelError, InvalidModelParametersError, ValueError)):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=500, detail="Trend operation failed")


def _amount(value: Decimal | str | int | float) -> str:
    return format(Decimal(str(value)), ".2f")


def _command_key(value: str | None, *, required: bool = False) -> str:
    key = str(value or "").strip()
    if required and not key:
        raise HTTPException(status_code=400, detail="Valid Idempotency-Key is required")
    key = key or f"inline-trend:{uuid.uuid4()}"
    if len(key) > 160:
        raise HTTPException(status_code=400, detail="Invalid Idempotency-Key")
    return key


def _request_id(request: Request) -> str:
    value = str(request.headers.get("X-Request-Id") or "").strip()
    return value[:96] if value else f"mini-app:{uuid.uuid4()}"


async def _inline_admin(session: SessionDep, *, user_id: uuid.UUID) -> AdminAccount:
    account = await session.scalar(
        select(AdminAccount).where(
            AdminAccount.user_id == user_id,
            AdminAccount.is_active.is_(True),
        )
    )
    if account is None:
        raise HTTPException(status_code=403, detail="Admin access required")
    AdminPolicy.authorize_action(account, "social.moderate", confirmed=True)
    return account


async def _customer_price(
    session: SessionDep,
    *,
    user_id: uuid.UUID,
    item: dict[str, Any],
) -> dict[str, Any]:
    retail = Decimal(str(item.get("cost_credits") or "0"))
    decision = await BillingAccessService.decision(
        session,
        user_id=user_id,
        retail_cost=retail,
    )
    view = dict(item)
    view["retail_cost_credits"] = _amount(decision.retail_cost)
    view["retail_cost_rox"] = _amount(decision.retail_cost)
    view["admin_free"] = decision.admin_free
    view["cost_credits"] = _amount(decision.effective_cost)
    view["cost_rox"] = _amount(decision.effective_cost)
    view["cost_rub"] = _amount(InternalCreditService.rubles_for(decision.effective_cost))
    if isinstance(view.get("quality_options"), list):
        priced_options: list[dict[str, Any]] = []
        for option in view["quality_options"]:
            if not isinstance(option, dict):
                continue
            option_retail = Decimal(str(option.get("cost_credits") or option.get("cost_rox") or "0"))
            if option_retail < 0:
                raise ValueError("Retail cost must not be negative")
            option_effective = Decimal("0.00") if decision.admin_free else option_retail
            priced = dict(option)
            priced["retail_cost_credits"] = _amount(option_retail)
            priced["retail_cost_rox"] = _amount(option_retail)
            priced["admin_free"] = decision.admin_free
            priced["cost_credits"] = _amount(option_effective)
            priced["cost_rox"] = _amount(option_effective)
            priced["cost_rub"] = _amount(InternalCreditService.rubles_for(option_effective))
            priced_options.append(priced)
        view["quality_options"] = priced_options
    return view


@router.get("")
async def list_trends(
    user: CurrentUserDep,
    session: SessionDep,
    limit: int = Query(default=50, ge=1, le=100),
    media_type: Literal["image", "video"] | None = Query(default=None),
) -> dict[str, object]:
    try:
        payload = await TrendService.list_public(session, limit=limit, media_type=media_type)
        items = [
            await _customer_price(session, user_id=user.id, item=dict(item))
            for item in payload.get("items", [])
        ]
        return {**payload, "items": items}
    except Exception as exc:
        raise _domain_error(exc) from exc


@router.delete("/audio/{reference_id}")
async def discard_template_audio(
    reference_id: uuid.UUID,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
) -> dict[str, bool]:
    from app.db.reference_models import UserReference
    from app.services.template_audio import TemplateAudioService

    try:
        await _inline_admin(session, user_id=user.id)
        row = await TemplateAudioService.discard(session, reference_id)
        url = row.source_url
        # Migrated assets may still belong to personal memory: never unlink those.
        shared = await session.scalar(select(UserReference.id).where(UserReference.source_url == url).limit(1))
        await session.commit()
        logging.getLogger(__name__).info(
            'template_audio_metadata_discarded reference_id=%s actor_user_id=%s request_id=%s',
            reference_id, user.id, _request_id(request),
        )
        if shared is None:
            ReferenceStaticStorage.remove_url(url)
        return {"deleted": True}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/manage")
async def inline_admin_trend_list(
    user: CurrentUserDep,
    session: SessionDep,
) -> dict[str, Any]:
    try:
        await _inline_admin(session, user_id=user.id)
        rows = list(
            (
                await session.scalars(
                    select(AdminTrend).order_by(AdminTrend.created_at.desc())
                )
            ).all()
        )
        models = [
            {**spec.public_dict(), "reference_capacity": TrendService.reference_capacity(spec), "ui_schema": build_public_model_ui_schema(spec.public_dict())}
            for spec in SPECS
            if spec.media_type in {"image", "video"}
        ]
        models.sort(key=lambda item: (str(item["media_type"]), str(item["family"]), str(item["title"])))
        return {
            "items": [TrendService.admin_view(item) for item in rows],
            "models": models,
            "limits": {"max_references": 16, "max_tags": 20},
        }
    except Exception as exc:
        raise _domain_error(exc) from exc


@router.post("/manage")
async def inline_admin_trend_create(
    payload: InlineTrendWriteRequest,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    try:
        account = await _inline_admin(session, user_id=user.id)
        title = payload.title.strip()
        recipe = await TrendService.validate_recipe(session, title=title, payload=payload.payload)
        command_key = _command_key(idempotency_key)
        # The ledger matches target_id as well as the idempotency key. A
        # random UUID here made an uncertain 502 retry conflict even if the
        # first create had already committed. Keep the target stable per admin
        # and request, as already done for folder trend creates.
        trend_id = uuid.uuid5(
            uuid.NAMESPACE_URL, f"ksu:inline-trend:{account.id}:{command_key}",
        )

        async def operation() -> dict[str, Any]:
            item = AdminTrend(
                id=trend_id,
                title=title,
                payload=recipe,
                is_active=payload.is_active,
                created_by_admin_id=account.id,
            )
            session.add(item)
            await session.flush()
            await TrendCollectionService.assign_from_tags(
                session,
                admin_id=account.id,
                trend_id=item.id,
                tags=recipe.get("tags") or [],
            )
            return TrendService.admin_view(item)

        result, replayed = await AdminCommandLedger.execute(
            session,
            idempotency_key=command_key,
            admin_user_id=account.id,
            request_id=_request_id(request),
            action="social.moderate",
            target_id=str(trend_id),
            request_payload={"operation": "trend.create.inline", "title": title, "payload": recipe},
            operation=operation,
        )
        await session.commit()
        return {**result, "idempotency_replayed": replayed}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.patch("/manage/{trend_id}")
async def inline_admin_trend_update(
    trend_id: uuid.UUID,
    payload: InlineTrendWriteRequest,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    try:
        account = await _inline_admin(session, user_id=user.id)
        title = payload.title.strip()
        existing = await session.scalar(select(AdminTrend).where(AdminTrend.id == trend_id))
        if existing is None:
            raise LookupError("Trend not found")
        recipe_payload = TrendWorkflowService.merge_admin_payload(existing.payload or {}, payload.payload)
        recipe = await TrendService.validate_recipe(session, title=title, payload=recipe_payload)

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
            await TrendCollectionService.assign_from_tags(
                session,
                admin_id=account.id,
                trend_id=item.id,
                tags=recipe.get("tags") or [],
            )
            return TrendService.admin_view(item)

        result, replayed = await AdminCommandLedger.execute(
            session,
            idempotency_key=_command_key(idempotency_key),
            admin_user_id=account.id,
            request_id=_request_id(request),
            action="social.moderate",
            target_id=str(trend_id),
            request_payload={"operation": "trend.update.inline", "title": title, "payload": payload.payload, "is_active": payload.is_active},
            operation=operation,
        )
        await session.commit()
        return {**result, "idempotency_replayed": replayed}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.delete("/manage/{trend_id}")
async def inline_admin_trend_deactivate(
    trend_id: uuid.UUID,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    try:
        account = await _inline_admin(session, user_id=user.id)

        async def operation() -> dict[str, Any]:
            item = await session.scalar(select(AdminTrend).where(AdminTrend.id == trend_id).with_for_update())
            if item is None:
                raise LookupError("Trend not found")
            item.is_active = False
            await session.flush()
            return TrendService.admin_view(item)

        result, replayed = await AdminCommandLedger.execute(
            session,
            idempotency_key=_command_key(idempotency_key),
            admin_user_id=account.id,
            request_id=_request_id(request),
            action="social.moderate",
            target_id=str(trend_id),
            request_payload={"operation": "trend.deactivate.inline"},
            operation=operation,
        )
        await session.commit()
        return {**result, "idempotency_replayed": replayed}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/manage/{trend_id}/activate")
async def inline_admin_trend_activate(
    trend_id: uuid.UUID,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    try:
        account = await _inline_admin(session, user_id=user.id)

        async def operation() -> dict[str, Any]:
            item = await session.scalar(select(AdminTrend).where(AdminTrend.id == trend_id).with_for_update())
            if item is None:
                raise LookupError("Trend not found")
            item.is_active = True
            await session.flush()
            return TrendService.admin_view(item)

        result, replayed = await AdminCommandLedger.execute(
            session,
            idempotency_key=_command_key(idempotency_key),
            admin_user_id=account.id,
            request_id=_request_id(request),
            action="social.moderate",
            target_id=str(trend_id),
            request_payload={"operation": "trend.activate.inline"},
            operation=operation,
        )
        await session.commit()
        return {**result, "idempotency_replayed": replayed}
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/{trend_id}/preview-thumbnail")
async def trend_preview_thumbnail(
    trend_id: uuid.UUID,
    session: SessionDep,
) -> Response:
    item = await session.get(AdminTrend, trend_id)
    if item is None or not item.is_active:
        raise HTTPException(status_code=404, detail="Trend preview not found")
    source_url = str((item.payload or {}).get("preview_url") or "")
    source = ReferenceStaticStorage.path_for_url(source_url)
    if source is None or not source.is_file():
        raise HTTPException(status_code=404, detail="Trend preview not found")
    thumbnail = ReferencePreviewService.cached_or_schedule(source_url)
    if thumbnail is None:
        return Response(status_code=202, headers={"Cache-Control": "no-store", "Retry-After": "1"})
    return FileResponse(
        thumbnail,
        media_type="image/webp",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/{trend_id}")
async def get_trend(
    trend_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
) -> dict[str, object]:
    try:
        item = await TrendService.get_public(session, trend_id=trend_id)
        return await _customer_price(session, user_id=user.id, item=item)
    except Exception as exc:
        raise _domain_error(exc) from exc


@router.get("/{trend_id}/workflow")
async def latest_trend_workflow(
    trend_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
) -> dict[str, Any]:
    try:
        return await TrendWorkflowService.latest_owned_view(
            session, trend_id=trend_id, user_id=user.id,
        )
    except Exception as exc:
        raise _domain_error(exc) from exc


@router.post("/{trend_id}/workflow", status_code=status.HTTP_201_CREATED)
async def create_trend_workflow(
    trend_id: uuid.UUID,
    payload: TrendWorkflowRequest,
    user: CurrentUserDep,
    session: SessionDep,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    try:
        run = await TrendWorkflowService.create_or_resume(
            session,
            user_id=user.id,
            trend_id=trend_id,
            command_key=_command_key(idempotency_key, required=True),
            request=payload.model_dump(mode="json"),
            request_id=_request_id(request),
        )
        return await TrendWorkflowService.public_view(session, run_id=run.id, user_id=user.id)
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/workflows/{run_id}")
async def get_trend_workflow(
    run_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
) -> dict[str, Any]:
    try:
        return await TrendWorkflowService.public_view(session, run_id=run_id, user_id=user.id)
    except Exception as exc:
        raise _domain_error(exc) from exc


@router.post("/workflows/{run_id}/steps/{step_key}/quote")
async def quote_trend_workflow_step(
    run_id: uuid.UUID,
    step_key: str,
    payload: TrendWorkflowStepRequest,
    user: CurrentUserDep,
    session: SessionDep,
    request: Request,
) -> dict[str, Any]:
    try:
        return await TrendWorkflowService.quote_step(
            session,
            run_id=run_id,
            step_key=step_key,
            user_id=user.id,
            request=payload.model_dump(mode="json"),
            request_id=_request_id(request),
        )
    except Exception as exc:
        raise _domain_error(exc) from exc


@router.post("/workflows/{run_id}/steps/{step_key}/run", status_code=status.HTTP_202_ACCEPTED)
async def run_trend_workflow_step(
    run_id: uuid.UUID,
    step_key: str,
    payload: TrendWorkflowStepRequest,
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    try:
        if payload.quoted_cost_rox is None:
            raise HTTPException(status_code=422, detail="quoted_cost_rox is required; request a fresh quote")
        await TrendWorkflowService.run_step(
            session,
            redis,
            run_id=run_id,
            step_key=step_key,
            user_id=user.id,
            command_key=_command_key(idempotency_key, required=True),
            request=payload.model_dump(mode="json"),
            request_id=_request_id(request),
        )
        result = await TrendWorkflowService.public_view(session, run_id=run_id, user_id=user.id)
        result["request_id"] = _request_id(request)
        return result
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/{trend_id}/share")
async def share_trend(
    trend_id: uuid.UUID,
    user: CurrentUserDep,
    session: SessionDep,
    web: bool = False,
) -> dict[str, str]:
    """Return a public trend share link for the current identity."""

    try:
        item = await TrendService.get_public(session, trend_id=trend_id)
    except Exception as exc:
        raise _domain_error(exc) from exc

    title = str(item.get("title") if isinstance(item, dict) else getattr(item, "title", "Тренд"))
    if web or user.telegram_id is None:
        origin = settings.public_base_url.rstrip("/")
        if not origin.startswith("https://") or origin not in configured_first_party_origins():
            logger.warning("trend_web_share_unavailable trend_id=%s reason=public_origin", trend_id)
            raise HTTPException(status_code=503, detail="Публичная ссылка на тренд не настроена")
        query = urlencode({"id": str(trend_id), "ref": web_referral_code(user.id)})
        link = settings.webhook_url(f"/mini-app/trend/?{query}")
        channel = "web"
    else:
        link = bot_start_link(trend_payload(trend_id, user.telegram_id))
        if not link:
            raise HTTPException(status_code=503, detail="Public bot link is not configured")
        channel = "telegram"

    share_text = f"Попробуй тренд «{title}» в ROXY ✨"
    share_url = f"https://t.me/share/url?{urlencode({'url': link, 'text': share_text})}"
    return {
        "id": str(trend_id),
        "link": link,
        "copy_link": link,
        "channel": channel,
        "share_text": share_text,
        "share_url": share_url,
    }


@router.post("/{trend_id}/quote")
async def quote_trend_run(
    trend_id: uuid.UUID, payload: RunTrendRequest, user: CurrentUserDep, session: SessionDep,
) -> dict[str, Any]:
    try:
        return await TrendService.quote_run(
            session, user_id=user.id, trend_id=trend_id,
            reference_urls=payload.reference_urls, video_reference_urls=payload.video_reference_urls,
            user_values=payload.user_values, resolution=payload.resolution, aspect_ratio=payload.aspect_ratio,
            reference_inputs=[entry.model_dump() for entry in payload.reference_inputs] if payload.reference_inputs is not None else None,
        )
    except Exception as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/{trend_id}/run", status_code=status.HTTP_202_ACCEPTED)
async def run_trend(
    trend_id: uuid.UUID,
    payload: RunTrendRequest,
    user: CurrentUserDep,
    session: SessionDep,
    redis: RedisDep,
) -> dict[str, object]:
    try:
        generation, trend_meta = await TrendService.run(
            session,
            redis,
            user_id=user.id,
            trend_id=trend_id,
            reference_urls=payload.reference_urls,
            video_reference_urls=payload.video_reference_urls,
            user_values=payload.user_values,
            resolution=payload.resolution,
            aspect_ratio=payload.aspect_ratio,
            reference_inputs=[entry.model_dump() for entry in payload.reference_inputs] if payload.reference_inputs is not None else None,
            quoted_cost_rox=payload.quoted_cost_rox,
        )
    except Exception as exc:
        await session.rollback()
        error = _domain_error(exc)
        if error.status_code == 500:
            logger.exception("Unexpected trend run failure trend_id=%s", trend_id)
        else:
            logger.info(
                "trend_run_rejected trend_id=%s status=%s failure_code=%s",
                trend_id, error.status_code,
                (error.headers or {}).get("X-Trend-Failure-Code", "validation_or_not_found"),
            )
        raise error from exc

    params = generation.parameters or {}
    return {
        "id": str(generation.id),
        "task_id": str(generation.id),
        "status": generation.status,
        "cost_credits": format(generation.cost_rox, ".2f"),
        "cost_rox": format(generation.cost_rox, ".2f"),
        "cost_rub": format(InternalCreditService.rubles_for(generation.cost_rox), ".2f"),
        "retail_cost_rox": str(params.get("_retail_cost_rox") or generation.cost_rox),
        "admin_free": bool(params.get("_admin_free", False)),
        "result_url": generation.result_url,
        **trend_meta,
    }
