from __future__ import annotations

import asyncio
import logging
import re
import hashlib
import uuid
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.admin_models import AdminTrend
from app.db.models import Generation
from app.providers.nexus import NANO_BANANA_MAX_REFERENCES, NANO_BANANA_MODELS
from app.services.credits import InternalCreditService
from app.services.generations import GenerationService
from app.services.happywan_contract import happywan_reference_requirements
from app.services.billing_access import BillingAccessService
from app.services.image_resolution_policy import image_resolution_options
from app.services.kling4_contract import KLING4_MAX_IMAGE_REFERENCES, KLING4_MAX_TOTAL_REFERENCES
from app.services.media_probe import still_image_size_on_disk
from app.services.model_catalog import ModelCatalog, ModelSpec
from app.services.model_routing import video_references
from app.services.model_ui_contract import MODEL_DEFAULTS, MODEL_FIELD_SUGGESTIONS
from app.services.reference_static import ReferenceStaticStorage
from app.services.template_video import TemplateVideoService
from app.services.seedance_reference_integrity import seedance_reference_requirements
from app.services.seedance25_contract import SEEDANCE25_MAX_VIDEO_REFS
from app.services.trend_collections import TrendCollectionService
from app.services.trend_references import (
    normalize_reference_schema, public_reference_schema, resolve_reference_inputs,
    merge_reference_urls, user_slots,
)
from app.services.trend_user_fields import (
    TrendUserFieldsError,
    normalize_trend_user_fields,
    render_trend_prompt,
)

logger = logging.getLogger(__name__)

_REFERENCE_LIST_FIELDS = (
    "reference_image_urls",
    "image_input",
    "image_urls",
    "input_urls",
)
_REFERENCE_SINGLE_FIELDS = (
    "image_url",
    "first_frame_url",
    "first_frame",
)


class TrendRecipeError(ValueError):
    pass


class TrendService:
    """Server-owned curated trend templates and one-tap generation orchestration."""

    @staticmethod
    def preview_thumbnail_url(trend_id: uuid.UUID, source_url: str | None) -> str | None:
        if not ReferenceStaticStorage.is_local_url(source_url):
            return None
        version = hashlib.sha256(str(source_url).encode("utf-8")).hexdigest()[:12]
        return f"/api/v1/trends/{trend_id}/preview-thumbnail?v={version}"

    @staticmethod
    def normalize_recipe(title: str, payload: dict[str, Any]) -> dict[str, Any]:
        if int(payload.get("schema_version", 1) or 1) == 2:
            from app.services.trend_workflows import TrendWorkflowService

            return TrendWorkflowService.normalize_recipe(title, payload)
        clean_title = str(title or "").strip()
        if not clean_title or len(clean_title) > 80:
            raise TrendRecipeError("Trend title must contain 1..80 characters")
        description = str(payload.get("description") or "").strip()
        if len(description) > 240:
            raise TrendRecipeError("Trend description must be at most 240 characters")
        model_id = str(payload.get("model_id") or payload.get("model") or "").strip()
        if not model_id:
            raise TrendRecipeError("model_id is required")
        spec = ModelCatalog.get(model_id)
        prompt = str(payload.get("prompt") or payload.get("prompt_text") or "").strip()
        if not prompt or len(prompt) > 8000:
            raise TrendRecipeError("Hidden trend prompt must contain 1..8000 characters")
        try:
            user_fields = normalize_trend_user_fields(payload.get("user_fields"), prompt=prompt)
        except TrendUserFieldsError as exc:
            raise TrendRecipeError(str(exc)) from exc
        preview_url = TrendService._safe_http_url(payload.get("preview_url"), field="preview_url")
        media_type = str(payload.get("media_type") or spec.media_type).strip().lower()
        if media_type not in {"image", "video"} or media_type != spec.media_type:
            raise TrendRecipeError("media_type must match the selected model")
        parameters = payload.get("parameters")
        if parameters is None:
            parameters = payload.get("generation_settings") or {}
        if not isinstance(parameters, dict):
            raise TrendRecipeError("parameters must be an object")
        parameters = dict(parameters)
        for key in ("model", "model_id", "kind", "user_input", "count"):
            parameters.pop(key, None)
        raw_input_mode = payload.get("input_mode") or payload.get("user_input") or "none"
        input_mode = str(raw_input_mode).strip().lower()
        if input_mode in {"photo", "image", "reference", "references"}:
            input_mode = "image"
        elif input_mode in {"none", "text", "prompt"}:
            input_mode = "none"
        else:
            raise TrendRecipeError("input_mode must be 'none' or 'image'")
        reference_field = TrendService._reference_field(spec)
        reference_capacity = TrendService.reference_capacity(spec)
        default_max = reference_capacity
        seedance_requirements = (
            seedance_reference_requirements(prompt) if spec.family == "seedance" else {"image": 0, "video": 0, "audio": 0}
        )
        if spec.id == "happywan":
            seedance_requirements = happywan_reference_requirements(prompt)
            if parameters.get("scenario") == "edit":
                if seedance_requirements["video"] != 1:
                    raise TrendRecipeError("Укажите одно исходное видео @Video1 для редактирования")
                if "duration" in parameters or "aspect_ratio" in parameters:
                    raise TrendRecipeError("Редактирование наследует длительность и формат исходного видео")
        if video_references(parameters) or parameters.get("input_video_url"):
            raise TrendRecipeError(
                "Video references are not supported in trends; preview videos are display-only. "
                "Use @VideoN slots for user uploads instead of static video inputs."
            )
        template_video_raw = payload.get("template_video_url")
        template_video_url = (
            TrendService._safe_http_url(template_video_raw, field="template_video_url")
            if template_video_raw else None
        )
        if template_video_url:
            if preview_url == template_video_url:
                raise TrendRecipeError("Upload a separate public trend preview; pinned video is a private recipe input")
            if spec.id != "kling-4.0":
                raise TrendRecipeError("Pinned template video is supported only by Kling 4.0 Omni")
            if str(parameters.get("aspect_ratio") or "") not in {"16:9", "9:16", "1:1", "21:9"}:
                raise TrendRecipeError("Pinned Kling 4.0 trend requires a fixed aspect ratio")
            if str(parameters.get("resolution") or "") not in {"720p", "1080p"}:
                raise TrendRecipeError("Pinned Kling 4.0 trend requires a fixed video resolution")
            if not re.search(r"@video_?1\b", prompt, flags=re.IGNORECASE):
                raise TrendRecipeError("Pinned Kling 4.0 prompt must mention @video_1")
        if spec.id == "kling-4.0":
            # The provider combines top-level images, videos, named elements,
            # and voices in one budget. A pinned clip occupies one video slot.
            # Bound the advertised optional maximum as well as the minimum:
            # validating only a two-photo minimum must not advertise ten
            # photos when static recipe inputs leave room for nine.
            elements = parameters.get("elements") or []
            voices = parameters.get("voices") or []
            if not isinstance(elements, list) or not isinstance(voices, list):
                raise TrendRecipeError("Kling 4 elements and voices must be arrays")
            remaining = max(
                0,
                KLING4_MAX_TOTAL_REFERENCES - len(elements) - len(voices) - int(bool(template_video_url)),
            )
            reference_capacity = min(reference_capacity, remaining)
            default_max = reference_capacity
        video_reference_count = int(seedance_requirements["video"])
        if video_reference_count and (spec.id not in {"seedance-2.5", "happywan"} or video_reference_count > SEEDANCE25_MAX_VIDEO_REFS):
            raise TrendRecipeError("Video references are not supported in trends for this model or reference count")
        required_user_images = int(seedance_requirements["image"])
        if spec.id == "kling-4.0":
            # Kling validates @image_N against actual declared image_urls.
            # Seedance already inferred this from its prompt, but Kling used
            # the admin's default minimum of one image and rejected @image_2.
            image_indexes = [
                int(match.group(1))
                for match in re.finditer(r"@image_?([1-9][0-9]*)(?!\w)", prompt, flags=re.I)
            ]
            if image_indexes:
                required_user_images = max(required_user_images, max(image_indexes))
            if required_user_images > reference_capacity:
                raise TrendRecipeError(
                    f"В промпте указано фото №{required_user_images}, "
                    f"но модель поддерживает не более {reference_capacity} фото."
                )
        if required_user_images:
            input_mode = "image"
        min_references = max(
            required_user_images,
            int(payload.get("min_references", 0 if template_video_url else 1 if input_mode == "image" else 0)),
        )
        max_references = max(
            min_references,
            int(payload.get("max_references", default_max if input_mode == "image" else 0)),
        )
        if min_references < 0 or max_references < min_references or max_references > 16:
            raise TrendRecipeError("Reference limits are invalid")
        if input_mode == "none" and (min_references or max_references):
            raise TrendRecipeError("Reference limits require input_mode='image'")
        if input_mode == "image" and reference_field is None:
            raise TrendRecipeError("Selected model does not accept image references")
        if input_mode == "image" and min_references > reference_capacity:
            raise TrendRecipeError(
                f"Selected model accepts at most {reference_capacity} reference images"
            )
        if input_mode == "image":
            # Clamp legacy/admin recipes to the provider capability. Existing
            # Nexus trends historically stored 8 even though Nexus accepts 4.
            max_references = min(max_references, reference_capacity)
        try:
            reference_schema = normalize_reference_schema(payload.get("reference_schema"), prompt=prompt)
        except ValueError as exc:
            raise TrendRecipeError(str(exc)) from exc
        if reference_schema:
            images = [s for s in reference_schema["slots"] if s["kind"] == "image"]
            if len(images) > reference_capacity:
                raise TrendRecipeError(f"Модель поддерживает не более {reference_capacity} фото")
            customer_images = user_slots(reference_schema, "image")
            customer_videos = user_slots(reference_schema, "video")
            if customer_videos and (spec.id not in {"seedance-2.5", "happywan"} or len(customer_videos) > SEEDANCE25_MAX_VIDEO_REFS):
                raise TrendRecipeError("Модель не поддерживает пользовательские видеореференсы")
            if any(not s["required"] for s in customer_videos):
                raise TrendRecipeError("Видеореференсы должны быть обязательными")
            admin_videos = [s for s in reference_schema["slots"] if s["kind"] == "video" and s["source"] == "admin"]
            if admin_videos and (spec.id != "kling-4.0" or len(admin_videos) != 1 or admin_videos[0].get("url") != template_video_url):
                raise TrendRecipeError("Заранее заданное видео требует закреплённого видео Kling 4.0")
            min_references = sum(s["required"] for s in customer_images)
            max_references = len(customer_images)
            video_reference_count = len(customer_videos)
            input_mode = "image" if images else "none"
        billing_seconds_raw = payload.get("billing_seconds")
        if billing_seconds_raw is None and spec.duration_field:
            billing_seconds_raw = parameters.get(spec.duration_field)
        billing_seconds = int(billing_seconds_raw) if billing_seconds_raw not in (None, "") else None
        if billing_seconds is not None and billing_seconds <= 0:
            raise TrendRecipeError("billing_seconds must be positive")
        if spec.id == "happywan" and parameters.get("scenario") != "edit":
            if billing_seconds is not None:
                parameters.setdefault("duration", billing_seconds)

        if (
            billing_seconds is not None
            and spec.duration_field
            and spec.duration_field in spec.required_fields
            and parameters.get(spec.duration_field) in (None, "")
        ):
            parameters[spec.duration_field] = billing_seconds
        tags = payload.get("tags") or []
        if not isinstance(tags, list):
            raise TrendRecipeError("tags must be an array")
        clean_tags = []
        for item in tags[:20]:
            value = str(item).strip().lower()
            if value and len(value) <= 40 and value not in clean_tags:
                clean_tags.append(value)
        sort_order = int(payload.get("sort_order", 0))
        if sort_order < -100_000 or sort_order > 100_000:
            raise TrendRecipeError("sort_order is out of range")
        usage_count = max(0, int(payload.get("usage_count", 0)))
        return {
            "schema_version": 1,
            "description": description,
            "media_type": media_type,
            "preview_url": preview_url,
            "model_id": spec.id,
            "prompt": prompt,
            "user_fields": user_fields,
            "parameters": parameters,
            "billing_seconds": billing_seconds,
            "input_mode": input_mode,
            "video_reference_count": video_reference_count,
            "template_video_url": template_video_url,
            "min_references": min_references,
            "max_references": max_references,
            "tags": clean_tags,
            "sort_order": sort_order,
            "usage_count": usage_count,
            **({"reference_schema": reference_schema} if reference_schema else {}),
        }

    @staticmethod
    async def validate_recipe(session: AsyncSession, *, title: str, payload: dict[str, Any]) -> dict[str, Any]:
        recipe = TrendService.normalize_recipe(title, payload)
        if recipe.get("schema_version") == 2:
            from app.services.trend_workflows import TrendWorkflowService

            return await TrendWorkflowService.validate_recipe(session, recipe)
        from app.services.template_audio import TemplateAudioService

        if recipe["model_id"] == "kling-4.0":
            video_indexes = [
                int(match.group(1))
                for match in re.finditer(
                    r"@video_([1-9][0-9]*)(?!\w)", recipe["prompt"], flags=re.I
                )
            ]
            if video_indexes and (
                not recipe["template_video_url"] or max(video_indexes) > 1
            ):
                raise TrendRecipeError(
                    "В промпте есть видео @video_1. Загрузите постоянное видео "
                    "в карточке шаблона или уберите ссылку на видео из промпта."
                )
        if recipe["template_video_url"]:
            await TemplateVideoService.verified(session, recipe["template_video_url"])
        if recipe.get("reference_schema"):
            await TrendService._verify_named_presets(session, recipe["reference_schema"])
        if TemplateAudioService.audio_urls(recipe["parameters"]):
            await TemplateAudioService.lock(session)
        refs = TrendService._validation_reference_urls(recipe["min_references"])
        parameters = TrendService._parameters_with_references(recipe, refs, template=True)
        try:
            with TemplateVideoService.authorized(session, recipe["template_video_url"]):
                await TrendService._prepare_recipe(
                    session, recipe,
                    model_id=recipe["model_id"],
                    prompt=recipe["prompt"],
                    parameters=parameters,
                    billing_seconds=recipe["billing_seconds"],
                )
            await TemplateAudioService.pin_recipe(session, recipe["parameters"])
        except ValueError as exc:
            raise TrendRecipeError(f"Trend generation recipe is invalid: {exc}") from exc
        return recipe

    @staticmethod
    async def _prepare_recipe(session: AsyncSession, recipe: dict[str, Any], **kwargs: Any):
        # Catalog/template inspection never admits a new generation. Legacy
        # aspect ratios stay readable until the user chooses a format for run.
        if recipe["video_reference_count"]:
            kwargs["future_reference_fields"] = ("reference_video_urls",)
        return await GenerationService.prepare_template_request(session, **kwargs)

    @staticmethod
    def admin_view(item: AdminTrend) -> dict[str, Any]:
        return {
            "id": str(item.id),
            "title": item.title,
            "payload": item.payload,
            "is_active": item.is_active,
            "created_at": item.created_at.isoformat(),
            "updated_at": item.updated_at.isoformat(),
        }

    @staticmethod
    async def list_public(
        session: AsyncSession,
        *,
        limit: int = 50,
        media_type: str | None = None,
    ) -> dict[str, Any]:
        collection_state = await TrendCollectionService.state(session)
        rows = list(
            (
                await session.scalars(
                    select(AdminTrend)
                    .where(AdminTrend.is_active.is_(True))
                    .order_by(AdminTrend.created_at.desc())
                )
            ).all()
        )
        items: list[dict[str, Any]] = []
        for row in rows:
            if (
                TrendCollectionService.assigned_collection(collection_state, row.id)
                != TrendCollectionService.DEFAULT_COLLECTION_ID
            ):
                continue
            try:
                view = await TrendService.public_view(session, row, include_image_quality_options=False)
            except (ValueError, KeyError):
                continue
            if media_type and view["media_type"] != media_type:
                continue
            items.append(view)
        items.sort(key=lambda item: (int(item["sort_order"]), item["created_at"]), reverse=True)
        return {"items": items[: max(1, min(limit, 100))]}

    @staticmethod
    async def get_public(session: AsyncSession, *, trend_id: uuid.UUID) -> dict[str, Any]:
        item = await session.get(AdminTrend, trend_id)
        if item is None or not item.is_active:
            raise LookupError("Trend not found")
        try:
            return await TrendService.public_view(session, item)
        except (ValueError, KeyError) as exc:
            raise LookupError("Trend not found") from exc

    @staticmethod
    async def public_view(
        session: AsyncSession, item: AdminTrend, *, include_image_quality_options: bool = True,
    ) -> dict[str, Any]:
        recipe = TrendService.normalize_recipe(item.title, item.payload or {})
        if recipe.get("schema_version") == 2:
            from app.services.trend_workflows import TrendWorkflowService

            return await TrendWorkflowService.public_trend_view(session, item, recipe)
        refs = TrendService._validation_reference_urls(recipe["min_references"])
        parameters = TrendService._parameters_with_references(recipe, refs, template=True)
        with TemplateVideoService.authorized(session, recipe["template_video_url"]):
            spec, _clean, cost, seconds, _unit = await TrendService._prepare_recipe(
                session, recipe,
                model_id=recipe["model_id"],
                prompt=recipe["prompt"],
                parameters=parameters,
                billing_seconds=recipe["billing_seconds"],
            )
        return {
            "id": str(item.id),
            "title": item.title,
            "description": recipe["description"],
            "media_type": recipe["media_type"],
            "preview_url": recipe["preview_url"],
            "preview_thumbnail_url": TrendService.preview_thumbnail_url(item.id, recipe["preview_url"]),
            "model": {"id": spec.id, "title": spec.title, "family": spec.family},
            "cost_credits": TrendService._amount(cost),
            "cost_rub": TrendService._amount(InternalCreditService.rubles_for(cost)),
            "billing_seconds": seconds,
            **({"cost_is_estimate": True} if spec.id == "happywan" and recipe["video_reference_count"] else {}),
            "reference_requirements": {
                "kind": "image" if recipe["template_video_url"] and recipe["max_references"] else "multimodal" if recipe["video_reference_count"] and recipe["max_references"]
                else "video" if recipe["video_reference_count"] else recipe["input_mode"],
                "min": recipe["min_references"] + recipe["video_reference_count"],
                "max": recipe["max_references"] + recipe["video_reference_count"],
                "image": {"min": recipe["min_references"], "max": recipe["max_references"]},
                "video": {"min": recipe["video_reference_count"], "max": recipe["video_reference_count"]},
            },
            "user_fields": recipe["user_fields"],
            **({"reference_schema": public_reference_schema(recipe["reference_schema"])} if recipe.get("reference_schema") else {}),
            "aspect_ratio_options": TrendService._aspect_ratio_options(recipe),
            "tags": recipe["tags"],
            "usage_count": recipe["usage_count"],
            "sort_order": recipe["sort_order"],
            "prompt_hidden": True,
            "prompt_actions_allowed": False,
            "created_at": item.created_at.isoformat(),
            **(
                {"quality_options": await TrendService._quality_options(session, recipe, refs)}
                if (include_image_quality_options or recipe["media_type"] != "image")
                and TrendService._resolution_options(recipe) and not recipe["template_video_url"]
                else {}
            ),
        }

    @staticmethod
    async def _prepare_run(
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        trend_id: uuid.UUID,
        reference_urls: list[str],
        video_reference_urls: list[str] | None = None,
        user_values: dict[str, str] | None = None,
        resolution: str | None = None,
        aspect_ratio: str | None = None,
        reference_inputs: list[dict[str, str]] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        item = await session.get(AdminTrend, trend_id)
        if item is None or not item.is_active:
            raise LookupError("Trend not found")
        recipe = TrendService.normalize_recipe(item.title, item.payload or {})
        if recipe.get("schema_version") == 2:
            raise TrendRecipeError(
                "This trend requires the sequential workflow API; direct v1 runs are disabled"
            )
        schema = recipe.get("reference_schema")
        if schema:
            if reference_urls or video_reference_urls:
                raise TrendRecipeError("Именные референсы нельзя смешивать с общим списком загрузок")
            try:
                reference_urls, video_reference_urls = resolve_reference_inputs(schema, reference_inputs)
            except ValueError as exc:
                raise TrendRecipeError(str(exc)) from exc
        elif reference_inputs is not None:
            raise TrendRecipeError("Этот тренд использует общий список референсов")
        if schema:
            from app.db.reference_models import UserReference
            for entry in reference_inputs or []:
                row = await session.scalar(select(UserReference).where(
                    UserReference.user_id == user_id,
                    UserReference.source_url == entry["url"],
                    UserReference.kind == entry["kind"],
                    UserReference.status == "ready",
                    UserReference.probe_status == "ready",
                ).limit(1))
                if row is None or not ReferenceStaticStorage.local_url_exists(row.source_url):
                    raise TrendRecipeError("Загрузите свой проверенный файл в соответствующий референс")
                # MIME alone cannot establish that video bytes are an image.
                if entry["kind"] == "image":
                    if not row.width or not row.height:
                        raise TrendRecipeError("Для фото нужен проверенный файл изображения")
                    if row.duration_ms:
                        # Old uploads can already have a synthetic duration stored.
                        # Recheck the owned local bytes; never exempt by MIME or extension.
                        path = ReferenceStaticStorage.path_for_url(row.source_url)
                        dimensions = await asyncio.to_thread(still_image_size_on_disk, path) if path else None
                        if dimensions != (row.width, row.height):
                            raise TrendRecipeError("Для фото нужен проверенный файл изображения")
                if entry["kind"] == "video" and (not row.video_codec or not row.duration_ms or row.duration_ms <= 0):
                    raise TrendRecipeError("Загрузите проверенный файл видео с видеодорожкой")
            await TrendService._verify_named_presets(session, schema)
        refs = [TrendService._safe_http_url(url, field="reference_url") for url in reference_urls]
        if len(refs) < recipe["min_references"] or len(refs) > recipe["max_references"]:
            raise TrendRecipeError(
                f"Trend requires {recipe['min_references']}..{recipe['max_references']} reference images"
            )
        if recipe["input_mode"] == "none" and refs:
            raise TrendRecipeError("This trend does not accept reference images")
        videos = [
            TrendService._safe_http_url(url, field="video_reference_url")
            for url in (video_reference_urls or [])
        ]
        if len(videos) != recipe["video_reference_count"]:
            raise TrendRecipeError(f"Trend requires {recipe['video_reference_count']} video references")
        if videos:
            from app.db.reference_models import UserReference
            for video in videos:
                owned = await session.scalar(select(UserReference.id).where(
                    UserReference.user_id == user_id, UserReference.source_url == video,
                    UserReference.kind == "video", UserReference.status == "ready",
                    UserReference.probe_status == "ready",
                ).limit(1))
                if owned is None:
                    raise TrendRecipeError("Upload and verify your video before launching this trend")
        parameters = TrendService._parameters_with_references(
            recipe,
            refs,
            video_reference_urls=videos,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            require_aspect_ratio=True,
        )
        try:
            rendered_prompt = render_trend_prompt(recipe["prompt"], recipe["user_fields"], user_values)
        except TrendUserFieldsError as exc:
            raise TrendRecipeError(str(exc)) from exc
        return recipe, parameters, rendered_prompt

    @staticmethod
    async def quote_run(
        session: AsyncSession, *, user_id: uuid.UUID, trend_id: uuid.UUID,
        reference_urls: list[str], video_reference_urls: list[str] | None = None,
        user_values: dict[str, str] | None = None, resolution: str | None = None,
        aspect_ratio: str | None = None, reference_inputs: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        recipe, parameters, prompt = await TrendService._prepare_run(
            session, user_id=user_id, trend_id=trend_id, reference_urls=reference_urls,
            video_reference_urls=video_reference_urls, user_values=user_values,
            resolution=resolution, aspect_ratio=aspect_ratio, reference_inputs=reference_inputs,
        )
        if recipe["model_id"] != "happywan":
            raise TrendRecipeError("Этот тренд не требует отдельного расчёта")
        previous = session.info.get("current_user_id")
        session.info["current_user_id"] = user_id
        try:
            with TemplateVideoService.authorized(session, recipe["template_video_url"]):
                _, _, cost, seconds, unit = await GenerationService.prepare_request(
                    session, model_id=recipe["model_id"], prompt=prompt, parameters=parameters,
                )
        finally:
            if previous is None:
                session.info.pop("current_user_id", None)
            else:
                session.info["current_user_id"] = previous
        decision = await BillingAccessService.decision(session, user_id=user_id, retail_cost=cost)
        return {"cost_rox": TrendService._amount(decision.effective_cost),
                "retail_cost_rox": TrendService._amount(decision.retail_cost),
                "admin_free": decision.admin_free, "billing_seconds": seconds,
                "unit_price_rox": TrendService._amount(unit)}

    @staticmethod
    async def run(
        session: AsyncSession, redis: Redis, *, user_id: uuid.UUID, trend_id: uuid.UUID,
        reference_urls: list[str], video_reference_urls: list[str] | None = None,
        user_values: dict[str, str] | None = None, resolution: str | None = None,
        aspect_ratio: str | None = None, reference_inputs: list[dict[str, str]] | None = None,
        quoted_cost_rox: Decimal | None = None,
    ) -> tuple[Generation, dict[str, Any]]:
        recipe, parameters, rendered_prompt = await TrendService._prepare_run(
            session, user_id=user_id, trend_id=trend_id, reference_urls=reference_urls,
            video_reference_urls=video_reference_urls, user_values=user_values,
            resolution=resolution, aspect_ratio=aspect_ratio, reference_inputs=reference_inputs,
        )
        if recipe["model_id"] == "happywan" and quoted_cost_rox is None:
            raise TrendRecipeError("Сначала рассчитайте и подтвердите стоимость HappyWan")
        with TemplateVideoService.authorized(session, recipe["template_video_url"]):
            generation = await GenerationService.create(
                session,
                redis,
                user_id=user_id,
                model_id=recipe["model_id"],
                prompt=rendered_prompt,
                parameters=parameters,
                billing_seconds=recipe["billing_seconds"],
                action_type="trend",
                **({"expected_cost_rox": quoted_cost_rox} if recipe["model_id"] == "happywan" else {}),
            )
        try:
            # Generation admission may have retained a stale trend in the identity
            # map while an administrator updated its recipe. Refresh under lock
            # before copying the payload so analytics cannot undo that edit.
            locked = await session.scalar(
                select(AdminTrend).where(AdminTrend.id == trend_id)
                .with_for_update().execution_options(populate_existing=True)
            )
            if locked is not None:
                payload = dict(locked.payload or {})
                payload["usage_count"] = max(0, int(payload.get("usage_count", 0))) + 1
                locked.payload = payload
                await session.commit()
        except Exception:
            await session.rollback()
            logger.warning("Trend usage analytics failed for %s", trend_id, exc_info=True)
        return generation, {
            "trend_id": str(trend_id),
            "prompt_hidden": True,
            "prompt_actions_allowed": False,
            "model": {"id": recipe["model_id"], "title": ModelCatalog.get(recipe["model_id"]).title},
        }

    @staticmethod
    async def _verify_named_presets(session: AsyncSession, schema: dict[str, Any]) -> None:
        from app.db.reference_models import TemplateImageReference
        for slot in schema["slots"]:
            if slot["source"] != "admin":
                continue
            if slot["kind"] == "video":
                await TemplateVideoService.verified(session, slot["url"])
                continue
            row = await session.scalar(select(TemplateImageReference).where(
                TemplateImageReference.source_url == slot["url"],
            ).with_for_update(read=True))
            if (row is None or row.status != "ready" or not row.content_type.startswith("image/")
                    or row.width <= 0 or row.height <= 0 or row.size_bytes <= 0
                    or not ReferenceStaticStorage.local_url_exists(row.source_url)):
                raise TrendRecipeError("Загрузите проверенное постоянное фото через редактор шаблона")

    @staticmethod
    def reference_capacity(spec: ModelSpec) -> int:
        field = TrendService._reference_field(spec)
        if field is None:
            return 0
        if field in _REFERENCE_SINGLE_FIELDS:
            return 1
        if spec.id in NANO_BANANA_MODELS:
            return NANO_BANANA_MAX_REFERENCES
        if spec.id == "kling-4.0":
            return KLING4_MAX_IMAGE_REFERENCES
        if spec.id == "happywan":
            return 16  # existing v1 trend form limit; direct creation supports 50
        return 8

    @staticmethod
    def _validation_reference_urls(count: int) -> list[str]:
        return [
            f"https://example.invalid/trend-reference-{index}.jpg"
            for index in range(1, max(0, int(count)) + 1)
        ]

    @staticmethod
    def _parameters_with_references(
        recipe: dict[str, Any],
        reference_urls: list[str],
        *,
        resolution: str | None = None,
        aspect_ratio: str | None = None,
        require_aspect_ratio: bool = False,
        video_reference_urls: list[str] | None = None,
        template: bool = False,
    ) -> dict[str, Any]:
        parameters = dict(recipe.get("parameters") or {})
        schema = recipe.get("reference_schema")
        if schema:
            reference_urls = merge_reference_urls(schema, "image", reference_urls)
        TrendService._apply_resolution_override(
            recipe, parameters, resolution=resolution, has_image_references=bool(reference_urls),
        )
        TrendService._apply_aspect_ratio_override(
            recipe,
            parameters,
            aspect_ratio=aspect_ratio,
            required=require_aspect_ratio,
        )
        spec = ModelCatalog.get(str(recipe["model_id"]))
        for field in (*_REFERENCE_LIST_FIELDS, *_REFERENCE_SINGLE_FIELDS):
            parameters.pop(field, None)
        videos = video_reference_urls or []
        if template:
            videos = [f"https://example.invalid/trend-video-{i + 1}.mp4" for i in range(recipe["video_reference_count"])]
        if videos:
            parameters["reference_video_urls"] = videos
        if recipe.get("template_video_url"):
            parameters["video_urls"] = [recipe["template_video_url"]]
        if not reference_urls:
            return parameters
        field = TrendService._reference_field(spec)
        if field is None:
            raise TrendRecipeError("Selected model does not accept image references")
        if field in _REFERENCE_SINGLE_FIELDS and len(reference_urls) != 1:
            raise TrendRecipeError("Selected model requires exactly one reference image")
        parameters[field] = reference_urls if field in _REFERENCE_LIST_FIELDS else reference_urls[0]
        return parameters

    @staticmethod
    def _aspect_ratio_options(recipe: dict[str, Any]) -> list[str]:
        if recipe.get("template_video_url"):
            return []
        model_id = str(recipe["model_id"])
        if model_id == "happywan" and recipe.get("parameters", {}).get("scenario") == "edit":
            return []
        spec = ModelCatalog.get(model_id)
        if "aspect_ratio" not in set(spec.known_fields):
            return []
        suggestions = MODEL_FIELD_SUGGESTIONS.get(model_id, {}).get("aspect_ratio") or []
        parameters = recipe.get("parameters") if isinstance(recipe.get("parameters"), dict) else {}
        current = str(parameters.get("aspect_ratio") or "").strip()
        options: list[str] = []
        for raw in (current, *suggestions):
            value = str(raw or "").strip()
            if not value or value.lower() in {"auto", "adaptive"}:
                continue
            if value not in options:
                options.append(value)
        return options

    @staticmethod
    def _apply_aspect_ratio_override(
        recipe: dict[str, Any],
        parameters: dict[str, Any],
        *,
        aspect_ratio: str | None,
        required: bool = False,
    ) -> None:
        if recipe.get("template_video_url"):
            if aspect_ratio not in (None, ""):
                raise TrendRecipeError("This trend uses a fixed aspect ratio")
            return
        options = TrendService._aspect_ratio_options(recipe)
        if not options:
            if aspect_ratio not in (None, ""):
                raise TrendRecipeError("This trend does not support aspect ratio selection")
            return
        if aspect_ratio in (None, ""):
            if required:
                raise TrendRecipeError("Aspect ratio is required")
            return
        selected = str(aspect_ratio).strip()
        if selected not in options:
            raise TrendRecipeError("Unsupported aspect ratio")
        parameters["aspect_ratio"] = selected

    @staticmethod
    def _resolution_options(
        recipe: dict[str, Any], *, has_image_references: bool | None = None,
    ) -> list[str]:
        model_id = str(recipe["model_id"])
        if recipe.get("media_type") == "image":
            return image_resolution_options(
                model_id,
                has_image_references=bool(recipe.get("min_references")) if has_image_references is None else has_image_references,
            )
        if recipe.get("media_type") != "video":
            return []
        spec = ModelCatalog.get(model_id)
        if "resolution" not in set(spec.known_fields):
            return []
        suggestions = MODEL_FIELD_SUGGESTIONS.get(model_id, {}).get("resolution") or []
        options: list[str] = []
        current = TrendService._default_resolution(recipe)
        for item in suggestions:
            value = str(item).strip()
            if value and value not in options:
                options.append(value)
        if current and current not in options:
            options.insert(0, current)
        return options

    @staticmethod
    def _default_resolution(recipe: dict[str, Any]) -> str | None:
        parameters = recipe.get("parameters") if isinstance(recipe.get("parameters"), dict) else {}
        current = str(parameters.get("resolution") or "").strip()
        if current:
            return current
        default = MODEL_DEFAULTS.get(str(recipe["model_id"]), {}).get("resolution")
        return str(default).strip() if default else None

    @staticmethod
    def _apply_resolution_override(
        recipe: dict[str, Any],
        parameters: dict[str, Any],
        *,
        resolution: str | None,
        has_image_references: bool | None = None,
    ) -> None:
        if recipe.get("template_video_url"):
            if resolution not in (None, ""):
                raise TrendRecipeError("This trend uses a fixed video quality")
            return
        if resolution in (None, ""):
            return
        selected = str(resolution).strip()
        options = TrendService._resolution_options(recipe, has_image_references=has_image_references)
        if not options:
            raise TrendRecipeError("This trend does not support resolution selection")
        if selected not in options:
            raise TrendRecipeError("Unsupported video quality" if recipe.get("media_type") == "video" else "Unsupported image resolution")
        parameters["resolution"] = selected

    @staticmethod
    async def _quality_options(
        session: AsyncSession,
        recipe: dict[str, Any],
        refs: list[str],
    ) -> list[dict[str, Any]]:
        schema = recipe.get("reference_schema")
        all_image_refs = merge_reference_urls(schema, "image", refs) if schema else refs
        options = TrendService._resolution_options(recipe, has_image_references=bool(all_image_refs))
        with_references = TrendService._resolution_options(recipe, has_image_references=True)
        default = TrendService._default_resolution(recipe)
        if default not in options:
            default = options[0] if options else None
        result: list[dict[str, Any]] = []
        for resolution in options:
            parameters = TrendService._parameters_with_references(recipe, refs, resolution=resolution, template=True)
            _spec, _clean, cost, seconds, _unit = await TrendService._prepare_recipe(
            session, recipe,
                model_id=recipe["model_id"],
                prompt=recipe["prompt"],
                parameters=parameters,
                billing_seconds=recipe["billing_seconds"],
            )
            result.append(
                {
                    "value": resolution,
                    "label": resolution,
                    "cost_credits": TrendService._amount(cost),
                    "cost_rox": TrendService._amount(cost),
                    "cost_rub": TrendService._amount(InternalCreditService.rubles_for(cost)),
                    "billing_seconds": seconds,
                    **({"cost_is_estimate": True} if recipe["model_id"] == "happywan" and recipe["video_reference_count"] else {}),
                    "default": resolution == default,
                    **({"requires_no_image_references": True}
                       if recipe["media_type"] == "image" and resolution not in with_references else {}),
                }
            )
        return result

    @staticmethod
    def _reference_field(spec: ModelSpec) -> str | None:
        known = set(spec.known_fields)
        for field in (*_REFERENCE_LIST_FIELDS, *_REFERENCE_SINGLE_FIELDS):
            if field in known:
                return field
        return None

    @staticmethod
    def _safe_http_url(value: Any, *, field: str) -> str:
        url = str(value or "").strip()
        if not url or len(url) > 4000:
            raise TrendRecipeError(f"{field} must be a valid HTTP(S) URL")
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise TrendRecipeError(f"{field} must be a valid HTTP(S) URL")
        return url

    @staticmethod
    def _amount(value: Decimal | str | int | float) -> str:
        return format(Decimal(str(value)), ".2f")
