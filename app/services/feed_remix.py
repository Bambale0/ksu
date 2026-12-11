from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.feed_models import FeedRemixEvent
from app.db.models import Generation
from app.services.aspect_ratio_policy import (
    explicit_aspect_ratio_options,
    is_auto_aspect_ratio,
    requires_explicit_aspect_ratio,
    sanitize_aspect_ratio_parameters,
    validate_generation_aspect_ratio,
)
from app.services.billing_access import BillingAccessService
from app.services.feed import FeedError, FeedService
from app.services.generations import GenerationService
from app.services.happywan_product import (
    REFERENCE_FIELDS as HAPPYWAN_REFERENCE_FIELDS,
    canonical_parameters as canonical_happywan_parameters,
)
from app.services.image_resolution_policy import image_resolution_options
from app.services.model_ui_contract import MODEL_DEFAULTS
from app.services.feed_seedance_replay import (
    PRIVATE_AUTHOR_REPLAY_MARKER,
    SEEDANCE_AUTHOR_REPLAY_MODEL_ID,
    build_seedance_motion_identity_prompt,
    canonicalize_seedance_author_prompt,
    seedance_identity_requirements,
    seedance_motion_original_prompt_max_chars,
)
from app.services.model_catalog import ModelCatalog, UnknownModelError
from app.services.seedance_prompt_limits import prompt_max_chars
from app.services.model_routing import REFERENCE_PARAMETER_FIELDS
from app.services.reference_resolver import ReferenceResolver
from app.services.references import ReferenceService


AUDIO_REFERENCE_FIELDS = frozenset(
    {
        "audio_url",
        "audio_urls",
        "reference_audio",
        "reference_audios",
        "reference_audio_url",
        "reference_audio_urls",
    }
)
REFERENCE_FIELDS = frozenset(REFERENCE_PARAMETER_FIELDS) | AUDIO_REFERENCE_FIELDS | frozenset(
    {"last_frame", "input_video_url"}
)


LEGACY_MAX_FEED_REFERENCES = 48
HAPPYWAN_MAX_FEED_REFERENCES = 50 + 10 + 10


class FeedRemixReferenceError(FeedError):
    pass


class FeedRemixService:
    """Server-owned feed repeat flow.

    Feed publications contribute the model, prompt and non-reference settings.
    Viewer-supplied media must belong to the current ROXY account. Seedance 2.5
    additionally restores an author's original video reference server-side for
    motion while replacing the person's identity with viewer-owned photos.
    Hidden prompts and author reference URLs remain server-side throughout.
    """

    @staticmethod
    def _source_model_ids(source: Generation) -> tuple[str, str]:
        parameters = dict(source.parameters or {})
        effective_model_id = str(parameters.get("_model_id") or "").strip()
        requested_model_id = str(parameters.get("_requested_model_id") or effective_model_id).strip()
        if not effective_model_id:
            raise FeedError("Source model is not reusable")
        try:
            ModelCatalog.get(effective_model_id)
            ModelCatalog.get(requested_model_id)
        except UnknownModelError as exc:
            raise FeedError("Source model is no longer available") from exc
        return requested_model_id, effective_model_id

    @staticmethod
    def _happywan_source_parameters(source: Generation) -> dict[str, Any]:
        try:
            return canonical_happywan_parameters(dict(source.parameters or {}), input_url=source.input_url)
        except ValueError as exc:
            raise FeedRemixReferenceError("Рецепт HappyWan недоступен для повтора") from exc

    @staticmethod
    def _reusable_parameters(source: Generation, effective_model_id: str) -> dict[str, Any]:
        spec = ModelCatalog.get(effective_model_id)
        allowed = set(spec.known_fields)
        private_fields = REFERENCE_FIELDS
        if effective_model_id == "happywan":
            private_fields = private_fields | {
                alias for aliases in HAPPYWAN_REFERENCE_FIELDS.values() for alias in aliases
            }
        result = sanitize_aspect_ratio_parameters({
            key: value
            for key, value in dict(source.parameters or {}).items()
            if not key.startswith("_")
            and key != "prompt"
            and key in allowed
            and key not in private_fields
        })
        if effective_model_id == "happywan" and result.get("scenario") == "edit":
            result.pop("duration", None)
            result.pop("aspect_ratio", None)
        return result

    @staticmethod
    def _aspect_ratio_options(model_id: str, *, has_image_references: bool) -> list[str]:
        # Kling frame mode derives the output frame from the image and requires
        # aspect_ratio to be omitted. Text-to-video keeps its explicit choices.
        if model_id == "kling-3.0" and has_image_references:
            return []
        return explicit_aspect_ratio_options(model_id)

    @staticmethod
    def _requires_aspect_ratio(
        source: Generation, model_id: str, *, options: list[str],
    ) -> bool:
        return bool(options) and (
            requires_explicit_aspect_ratio(model_id)
            or is_auto_aspect_ratio((source.parameters or {}).get("aspect_ratio"))
        )

    @classmethod
    def _reference_requirements(
        cls,
        source: Generation,
        effective_model_id: str,
    ) -> dict[str, int | bool]:
        if effective_model_id in {"kling-4.0", "kling-4.0-keyframe"}:
            from app.services.kling4_contract import kling4_reference_slots

            slots = kling4_reference_slots(dict(source.parameters or {}))
            return {**{f"{kind}_count": sum(slot_kind == kind for slot_kind, _ in slots) for kind in ("image", "video", "audio")}, "required": bool(slots)}
        if effective_model_id == "happywan":
            # HappyWan prompt indexes refer to ordered slots, even for duplicate URLs.
            recipe = cls._happywan_source_parameters(source)
            counts = {f"{kind}_count": len(recipe.get(fields[0], [])) for kind, fields in HAPPYWAN_REFERENCE_FIELDS.items()}
            return {**counts, "required": any(counts.values())}
        context = ReferenceResolver.generation_context(source)
        if effective_model_id == SEEDANCE_AUTHOR_REPLAY_MODEL_ID:
            return seedance_identity_requirements(
                source_image_count=len(context.reference_images),
            )
        image_count = len(context.reference_images)
        video_count = len(context.reference_videos)
        audio_count = len(context.reference_audios)
        return {
            "image_count": image_count,
            "video_count": video_count,
            "audio_count": audio_count,
            "required": bool(image_count or video_count or audio_count),
        }

    @staticmethod
    def _root_source_id(source: Generation) -> uuid.UUID:
        return source.source_feed_gen_id or source.id

    @staticmethod
    def _assert_root_source(source: Generation) -> None:
        if source.source_feed_gen_id is not None:
            raise FeedRemixReferenceError("A repeated work cannot be used as a new feed repeat")

    @classmethod
    async def prepare(
        cls,
        session: AsyncSession,
        *,
        source_generation_id: uuid.UUID,
        viewer_user_id: uuid.UUID,
        surface: str,
    ) -> dict[str, Any]:
        source = await FeedService.assert_surface_visible(
            session,
            source_generation_id,
            surface=surface,
        )
        cls._assert_root_source(source)
        requested_model_id, effective_model_id = cls._source_model_ids(source)
        card = await FeedService.to_card(
            session,
            source,
            viewer_user_id=viewer_user_id,
            surface=surface,
        )
        prompt_hidden = bool(card.get("prompt_hidden"))
        source_context = ReferenceResolver.generation_context(source)
        source_prompt = source.prompt
        source_has_video_reference = (
            bool(source_context.reference_videos)
            if effective_model_id == SEEDANCE_AUTHOR_REPLAY_MODEL_ID
            else None
        )
        if effective_model_id == SEEDANCE_AUTHOR_REPLAY_MODEL_ID:
            source_prompt = canonicalize_seedance_author_prompt(
                source.prompt,
                source_image_count=len(source_context.reference_images),
                source_video_count=len(source_context.reference_videos),
                source_audio_count=len(source_context.reference_audios),
            )
        requirements = cls._reference_requirements(source, effective_model_id)
        prompt_limit = prompt_max_chars(effective_model_id)
        if source_has_video_reference:
            prompt_limit = seedance_motion_original_prompt_max_chars(
                identity_count=int(requirements["image_count"]),
                max_chars=prompt_limit,
            )
            if prompt_hidden:
                # Hidden prompts cannot be shortened by the viewer, so fail
                # during prepare rather than after upload/quote.
                build_seedance_motion_identity_prompt(
                    source_prompt,
                    identity_count=int(requirements["image_count"]),
                    max_chars=prompt_max_chars(effective_model_id),
                )
        settings = cls._reusable_parameters(source, effective_model_id)
        ratio_options = cls._aspect_ratio_options(
            effective_model_id, has_image_references=bool(source_context.reference_images),
        )
        if effective_model_id == "happywan" and settings.get("scenario") == "edit":
            ratio_options = []
        resolution_options = image_resolution_options(
            effective_model_id, has_image_references=bool(requirements["image_count"]),
        )
        reference_resolution_options = image_resolution_options(effective_model_id, has_image_references=True)
        default_resolution = settings.get("resolution") or MODEL_DEFAULTS.get(effective_model_id, {}).get("resolution")
        return {
            "source_generation_id": str(source.id),
            "source_feed_gen_id": str(cls._root_source_id(source)),
            "surface": surface,
            "model_id": requested_model_id,
            "effective_model_id": effective_model_id,
            "model_title": ModelCatalog.get(effective_model_id).title,
            "prompt_max_length": prompt_limit,
            "prompt": "" if prompt_hidden else source_prompt,
            "prompt_hidden": prompt_hidden,
            "prompt_editable": not prompt_hidden,
            "settings": settings,
            "aspect_ratio_options": ratio_options,
            "aspect_ratio_required": cls._requires_aspect_ratio(
                source, effective_model_id, options=ratio_options,
            ),
            "default_aspect_ratio": (
                settings.get("aspect_ratio") if settings.get("aspect_ratio") in ratio_options else None
            ),
            "resolution_options": resolution_options,
            "resolution_options_with_references": reference_resolution_options,
            "default_resolution": default_resolution if default_resolution in resolution_options else (resolution_options[0] if resolution_options else None),
            "billing_seconds": None if effective_model_id == "happywan" else (source.parameters or {}).get("_billing_seconds"),
            "reference_requirements": requirements,
            "source_has_video_reference": source_has_video_reference,
            "preview_url": card.get("preview_url") or card.get("result_url"),
            "media": card.get("media") or [],
        }

    @classmethod
    async def _owned_reference_urls(
        cls,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        reference_ids: list[uuid.UUID],
        preserve_slots: bool = False,
    ) -> dict[str, list[str]]:
        try:
            rows = await ReferenceService.resolve_owned(
                session,
                user_id=user_id,
                reference_ids=reference_ids,
            )
        except LookupError as exc:
            raise FeedRemixReferenceError("One or more references are unavailable") from exc

        if preserve_slots:
            entries = dict(zip(dict.fromkeys(reference_ids), rows, strict=True))
            rows = [entries[reference_id] for reference_id in reference_ids]
        by_kind: dict[str, list[str]] = {"image": [], "video": [], "audio": []}
        for row in rows:
            if row.kind in by_kind:
                by_kind[row.kind].append(row.source_url)
        return by_kind

    @staticmethod
    def _assert_reference_requirements(
        requirements: dict[str, int | bool],
        references: dict[str, list[str]],
    ) -> None:
        labels = {"image": "image", "video": "video", "audio": "audio"}
        missing: list[str] = []
        for kind in ("image", "video", "audio"):
            expected = int(requirements.get(f"{kind}_count") or 0)
            supplied = len(references.get(kind) or [])
            if supplied < expected:
                missing.append(f"{expected} {labels[kind]} reference(s)")
        if missing:
            raise FeedRemixReferenceError(
                "Add your own references before repeating: " + ", ".join(missing)
            )

    @staticmethod
    def _parameters_with_owned_references(
        base: dict[str, Any],
        references: dict[str, list[str]],
    ) -> dict[str, Any]:
        parameters = dict(base)
        images = references.get("image") or []
        videos = references.get("video") or []
        audios = references.get("audio") or []
        if images:
            parameters["reference_images"] = images
        if videos:
            parameters["reference_videos"] = videos
        if audios:
            parameters["reference_audio_urls"] = audios
        return parameters

    @staticmethod
    def _assert_seedance_identity_references(
        references: dict[str, list[str]],
        *,
        expected_image_count: int,
    ) -> None:
        if references.get("video") or references.get("audio"):
            raise FeedRemixReferenceError(
                "For this Seedance repeat, add identity photo references only"
            )
        if len(references.get("image") or []) != expected_image_count:
            raise FeedRemixReferenceError(
                f"For this Seedance repeat, add exactly {expected_image_count} identity photo(s)"
            )

    @classmethod
    def _seedance_replay_parameters(
        cls,
        base: dict[str, Any],
        *,
        source: Generation,
        viewer_references: dict[str, list[str]],
        expected_image_count: int,
    ) -> tuple[dict[str, Any], list[str]]:
        cls._assert_seedance_identity_references(
            viewer_references,
            expected_image_count=expected_image_count,
        )
        source_context = ReferenceResolver.generation_context(source)
        parameters = dict(base)
        parameters.pop("omni_reference_task_type", None)
        viewer_images = viewer_references.get("image") or []
        if viewer_images:
            parameters["reference_images"] = viewer_images
        if source_context.reference_videos:
            parameters["reference_videos"] = source_context.reference_videos
        if source_context.reference_audios:
            parameters["reference_audio_urls"] = source_context.reference_audios
        return parameters, source_context.reference_videos

    @classmethod
    async def _composition(
        cls,
        session: AsyncSession,
        *,
        source_generation_id: uuid.UUID,
        remix_author_id: uuid.UUID,
        surface: str,
        prompt_override: str | None,
        reference_ids: list[uuid.UUID],
        confirm_own_references: bool,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
    ) -> tuple[Generation, str, str, dict[str, Any], int | None]:
        if not confirm_own_references:
            raise FeedRemixReferenceError("Confirm your own references before repeating")

        source = await FeedService.assert_surface_visible(
            session,
            source_generation_id,
            surface=surface,
        )
        cls._assert_root_source(source)
        requested_model_id, effective_model_id = cls._source_model_ids(source)
        requirements = cls._reference_requirements(source, effective_model_id)
        is_happywan = effective_model_id == "happywan"
        if not is_happywan and len(reference_ids) > LEGACY_MAX_FEED_REFERENCES:
            raise FeedRemixReferenceError("Слишком много референсов")
        if is_happywan:
            references = await cls._owned_reference_urls(
                session, user_id=remix_author_id, reference_ids=reference_ids, preserve_slots=True,
            )
        else:
            references = await cls._owned_reference_urls(
                session, user_id=remix_author_id, reference_ids=reference_ids,
            )
        cls._assert_reference_requirements(requirements, references)

        source_context = ReferenceResolver.generation_context(source)
        prompt = source.prompt
        if source.feed_prompt_visible and source.source_feed_gen_id is None and prompt_override is not None:
            prompt = prompt_override.strip()
        if effective_model_id == SEEDANCE_AUTHOR_REPLAY_MODEL_ID:
            prompt = canonicalize_seedance_author_prompt(
                prompt,
                source_image_count=len(source_context.reference_images),
                source_video_count=len(source_context.reference_videos),
                source_audio_count=len(source_context.reference_audios),
            )
        base = cls._reusable_parameters(source, effective_model_id)
        if resolution is not None:
            if resolution not in image_resolution_options(
                effective_model_id, has_image_references=bool(references.get("image")),
            ):
                raise FeedRemixReferenceError("Выберите доступное разрешение изображения для повтора")
            base["resolution"] = resolution
        ratio_options = cls._aspect_ratio_options(
            effective_model_id, has_image_references=bool(references.get("image")),
        )
        if is_happywan and base.get("scenario") == "edit":
            ratio_options = []
        if aspect_ratio is not None:
            if aspect_ratio not in ratio_options:
                raise FeedRemixReferenceError("Выберите доступный формат для этого режима повтора")
            base["aspect_ratio"] = aspect_ratio
        selected_ratio = base.get("aspect_ratio")
        if cls._requires_aspect_ratio(source, effective_model_id, options=ratio_options) and (
            not isinstance(selected_ratio, str) or not selected_ratio.strip()
        ):
            raise FeedRemixReferenceError("Выберите формат изображения или видео для повтора")
        validate_generation_aspect_ratio(effective_model_id, base)
        if effective_model_id == SEEDANCE_AUTHOR_REPLAY_MODEL_ID:
            parameters, author_videos = cls._seedance_replay_parameters(
                base,
                source=source,
                viewer_references=references,
                expected_image_count=int(requirements["image_count"]),
            )
            if author_videos:
                prompt = build_seedance_motion_identity_prompt(
                    prompt,
                    identity_count=len(references.get("image") or []),
                    max_chars=prompt_max_chars(effective_model_id),
                )
        elif effective_model_id in {"kling-4.0", "kling-4.0-keyframe"}:
            from app.services.kling4_contract import Kling4ContractError, replace_kling4_references

            try:
                parameters = replace_kling4_references(dict(source.parameters or {}), base, references)
            except Kling4ContractError as exc:
                raise FeedRemixReferenceError(str(exc)) from exc
        else:
            parameters = cls._parameters_with_owned_references(base, references)
        billing_seconds = None if is_happywan else (source.parameters or {}).get("_billing_seconds")
        return source, requested_model_id, prompt, parameters, billing_seconds

    @classmethod
    async def quote(
        cls,
        session: AsyncSession,
        *,
        source_generation_id: uuid.UUID,
        remix_author_id: uuid.UUID,
        surface: str,
        prompt_override: str | None,
        reference_ids: list[uuid.UUID],
        confirm_own_references: bool,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
    ) -> dict[str, Any]:
        _source, model_id, prompt, parameters, billing_seconds = await cls._composition(
            session,
            source_generation_id=source_generation_id,
            remix_author_id=remix_author_id,
            surface=surface,
            prompt_override=prompt_override,
            reference_ids=reference_ids,
            confirm_own_references=confirm_own_references,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
        )
        spec, _clean, retail_cost, seconds, unit_price = await GenerationService.prepare_request(
            session,
            model_id=model_id,
            prompt=prompt,
            input_url=None,
            parameters=parameters,
            billing_seconds=billing_seconds,
        )
        billing = await BillingAccessService.decision(
            session,
            user_id=remix_author_id,
            retail_cost=retail_cost,
        )
        return {
            "model_id": spec.id,
            "cost_rox": format(billing.effective_cost, ".2f"),
            "retail_cost_rox": format(billing.retail_cost, ".2f"),
            "unit_price_rox": format(Decimal(unit_price), ".2f"),
            "billing_seconds": seconds,
            "admin_free": billing.admin_free,
        }

    @classmethod
    async def launch(
        cls,
        session: AsyncSession,
        redis: Redis,
        *,
        source_generation_id: uuid.UUID,
        remix_author_id: uuid.UUID,
        surface: str,
        prompt_override: str | None,
        reference_ids: list[uuid.UUID],
        confirm_own_references: bool,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
    ) -> Generation:
        source, model_id, prompt, parameters, billing_seconds = await cls._composition(
            session,
            source_generation_id=source_generation_id,
            remix_author_id=remix_author_id,
            surface=surface,
            prompt_override=prompt_override,
            reference_ids=reference_ids,
            confirm_own_references=confirm_own_references,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
        )
        root_source_id = cls._root_source_id(source)
        generation = await GenerationService.create(
            session,
            redis,
            user_id=remix_author_id,
            model_id=model_id,
            prompt=prompt,
            input_url=None,
            parameters=parameters,
            billing_seconds=billing_seconds,
            source_feed_gen_id=root_source_id,
            parent_generation_id=source.id,
            action_type="remix",
            commit=False,
            wake=False,
        )
        if cls._source_model_ids(source)[1] == SEEDANCE_AUTHOR_REPLAY_MODEL_ID:
            generation.parameters = {
                **dict(generation.parameters or {}),
                PRIVATE_AUTHOR_REPLAY_MARKER: True,
            }
        session.add(
            FeedRemixEvent(
                source_generation_id=source.id,
                remix_generation_id=generation.id,
                source_author_id=source.user_id,
                remix_author_id=remix_author_id,
                credits_spent=Decimal(generation.cost_rox),
            )
        )
        await session.commit()
        await GenerationService.wake(redis, [generation.id])
        return generation
