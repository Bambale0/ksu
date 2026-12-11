import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Generation
from app.services.abuse_protection import AbuseProtectionService, GenerationAdmissionService
from app.services.aspect_ratio_policy import validate_generation_aspect_ratio
from app.services.billing_access import BillingAccessService
from app.services.credits import InternalCreditService
from app.services.generation_reliability import GenerationOutboxService
from app.services.generation_progress import enqueue_generation_progress
from app.services.generation_provider_routing import configured_route, select_kling4_route
from app.services.model_catalog import InvalidModelParametersError, ModelCatalog, ModelSpec
from app.services.model_routing import resolve_model_request, video_references
from app.services.seedance25_contract import normalize_seedance25_input
from app.services.seedance_prompt_limits import validate_prompt_length
from app.services.seedance_reference_integrity import missing_seedance_reference_tags
from app.services.wallet import WalletService

logger = logging.getLogger(__name__)

MAX_GENERATION_QUANTITY = 4
VIDEO_REFERENCE_PRICE_MULTIPLIER = Decimal("2")


class GenerationService:
    # Kept for compatibility with older deployments/metrics. The worker no longer
    # treats this Redis list as the durable source of work.
    QUEUE_KEY = "queue:generations"
    WAKE_KEY = "wake:generations"

    @classmethod
    async def wake(cls, redis: Redis, generation_ids: list[uuid.UUID]) -> None:
        """Wake workers only after the transaction owning these generations commits."""
        if not generation_ids:
            return
        try:
            await redis.rpush(cls.WAKE_KEY, *[str(generation_id) for generation_id in generation_ids])
        except RedisError:
            logger.warning(
                "Redis wake-up failed for %s generation(s); outbox will recover them",
                len(generation_ids),
            )

    @classmethod
    async def _resolve_billing_seconds(
        cls,
        session: AsyncSession,
        *,
        model_id: str,
        parameters: dict[str, Any],
        billing_seconds: int | None,
    ) -> int | None:
        if billing_seconds is not None:
            return billing_seconds
        if model_id != "grok-video-upscale":
            return None

        task_id = str(parameters.get("task_id") or "")
        if not task_id:
            return None
        source = await session.scalar(
            select(Generation).where(
                Generation.provider == "kie",
                Generation.external_id == task_id,
            )
        )
        if source is None:
            return None
        source_seconds = (source.parameters or {}).get("_billing_seconds")
        try:
            return int(source_seconds) if source_seconds is not None else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _apply_input_url(spec: ModelSpec, parameters: dict[str, Any], input_url: str | None) -> None:
        if not input_url:
            return
        if any(
            parameters.get(key)
            for key in (
                "image_url",
                "image_urls",
                "image_input",
                "input_urls",
                "first_frame_url",
                "first_frame",
            )
        ):
            return
        fields = set(spec.known_fields)
        if "first_frame_url" in fields:
            parameters["first_frame_url"] = input_url
        elif "image_urls" in fields:
            parameters["image_urls"] = [input_url]
        elif "input_urls" in fields:
            parameters["input_urls"] = [input_url]
        elif "image_input" in fields:
            parameters["image_input"] = [input_url]
        elif "image_url" in fields:
            parameters["image_url"] = input_url
        elif "first_frame" in fields:
            parameters["first_frame"] = input_url

    @staticmethod
    def _effective_unit_price(
        *,
        model_id: str,
        parameters: dict[str, Any],
    ) -> Decimal:
        """Resolve public ROX price, including quality-sensitive tariff tiers.

        GENERATION_PRICING_JSON is operator-owned public ROX. Older catalog defaults
        remain legacy 10-RUB credits for models that have no explicit ROXY tariff.
        """

        overrides = ModelCatalog._pricing_overrides()
        override = overrides.get(model_id)
        if isinstance(override, dict):
            for tier_key, parameter_key in (
                ("by_resolution", "resolution"),
                ("by_quality", "quality"),
                ("by_mode", "mode"),
            ):
                tiers = override.get(tier_key)
                selected = str(parameters.get(parameter_key) or "")
                if isinstance(tiers, dict) and selected in tiers:
                    value = Decimal(str(tiers[selected]))
                    if value <= 0:
                        raise ValueError(f"Model tariff {model_id}.{tier_key}.{selected} must be positive")
                    return value

        value = ModelCatalog.unit_price(model_id)
        if model_id not in overrides:
            value = InternalCreditService.legacy_credits_to_rox(value)
        if value <= 0:
            raise ValueError(f"Model tariff {model_id} must be positive")
        return value

    @staticmethod
    def _provider_model_snapshot(spec: ModelSpec, clean: dict[str, Any]) -> str:
        # Veo uses a dedicated API where veo_model is the actual upstream variant.
        # Every Market-backed model uses the catalog's exact callable model id.
        if spec.id == "veo-3.1":
            return str(clean.get("veo_model") or spec.kie_model)
        return spec.kie_model

    @classmethod
    async def _prepare_request_contract(
        cls,
        session: AsyncSession,
        *,
        model_id: str,
        prompt: str,
        input_url: str | None = None,
        parameters: dict[str, Any] | None = None,
        billing_seconds: int | None = None,
    ) -> tuple[ModelSpec, dict[str, Any], Decimal, int | None, Decimal]:
        merged = dict(parameters or {})
        if prompt and not merged.get("prompt"):
            merged["prompt"] = prompt

        routed = resolve_model_request(model_id, merged, input_url=input_url)
        merged = routed.parameters
        if routed.model_id == "happywan":
            from app.services.happywan_product import prepare
            return await prepare(session, merged)
        if routed.model_id == "grok-image-t2i" and merged.get("aspect_ratio") in (None, ""):
            # The public Grok image card can route I2I -> T2I when no image is
            # supplied. The provider requires a concrete ratio even when the
            # original I2I form has no ratio field. Use its supported square
            # default before pricing, wallet debit, or the provider outbox.
            merged["aspect_ratio"] = "1:1"

        if routed.spec.family == "seedance":
            image_refs = merged.get("reference_image_urls")
            video_refs = merged.get("reference_video_urls")
            audio_refs = merged.get("reference_audio_urls")
            image_count = len(image_refs) if isinstance(image_refs, list) else int(bool(image_refs))
            video_count = len(video_refs) if isinstance(video_refs, list) else int(bool(video_refs))
            audio_count = len(audio_refs) if isinstance(audio_refs, list) else int(bool(audio_refs))
            missing_tags = missing_seedance_reference_tags(
                str(merged.get("prompt") or ""),
                image_count=image_count,
                video_count=video_count,
                audio_count=audio_count,
            )
            if missing_tags:
                logger.warning(
                    "Seedance request blocked before billing: model=%s missing_tags=%s image_refs=%s video_refs=%s audio_refs=%s",
                    routed.model_id,
                    missing_tags,
                    image_count,
                    video_count,
                    audio_count,
                )
                raise InvalidModelParametersError(
                    "Промпт ссылается на референс, которого нет в текущей генерации: "
                    + ", ".join(missing_tags)
                    + ". Загрузите нужное медиа или уберите ссылку из промпта."
                )

        try:
            validate_prompt_length(routed.model_id, merged.get("prompt", ""))
        except ValueError as exc:
            raise InvalidModelParametersError(str(exc)) from exc

        if routed.model_id == "seedance-2.5":
            # Validate the current provider contract before wallet debit. This also
            # normalizes old saved drafts (for example obsolete fixed_lens).
            merged = normalize_seedance25_input(merged)

        has_video_reference = bool(video_references(merged))
        resolved_seconds = await cls._resolve_billing_seconds(
            session,
            model_id=routed.model_id,
            parameters=merged,
            billing_seconds=billing_seconds,
        )
        spec, clean, _catalog_cost, seconds, _catalog_unit_price = ModelCatalog.prepare(
            routed.model_id,
            merged,
            billing_seconds=resolved_seconds,
        )
        unit_price = cls._effective_unit_price(model_id=spec.id, parameters=clean)
        if has_video_reference:
            unit_price *= VIDEO_REFERENCE_PRICE_MULTIPLIER
        multiplier = Decimal(seconds) if spec.price_mode == "per_second" and seconds is not None else Decimal("1")
        cost_rox = (unit_price * multiplier).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return spec, clean, cost_rox, seconds, unit_price

    @classmethod
    async def prepare_template_request(
        cls, session: AsyncSession, *, model_id: str, prompt: str,
        input_url: str | None = None, parameters: dict[str, Any] | None = None,
        billing_seconds: int | None = None,
        future_reference_fields: tuple[str, ...] = (),
    ) -> tuple[ModelSpec, dict[str, Any], Decimal, int | None, Decimal]:
        """Read/validate templates without applying new-generation ratio policy.

        Only explicitly identified future media slots skip metadata probes. Fixed
        template media retain trusted billing, size and duration validation.
        """
        from app.services.model_spec_trusted_media_audit import (
            resolve_trusted_billing_seconds,
            validate_reference_duration_contracts,
        )
        from app.services.reference_size_contract import validate_reference_sizes

        source = dict(parameters or {})
        if prompt and not source.get("prompt"):
            source["prompt"] = prompt
        routed = resolve_model_request(model_id, source, input_url=input_url)
        if routed.model_id == "happywan":
            from app.services.happywan_product import prepare
            return await prepare(session, routed.parameters, future_reference_fields=future_reference_fields)
        trusted_seconds = await resolve_trusted_billing_seconds(
            session, model_id=routed.model_id,
            parameters={key: value for key, value in routed.parameters.items() if key not in future_reference_fields},
            client_billing_seconds=billing_seconds,
        )
        spec, clean, cost, seconds, unit_price = await cls._prepare_request_contract(
            session, model_id=model_id, prompt=prompt, input_url=input_url,
            parameters=parameters, billing_seconds=trusted_seconds,
        )
        clean = {key: value for key, value in clean.items() if key in spec.known_fields}
        real_parameters = {key: value for key, value in clean.items() if key not in future_reference_fields}
        await validate_reference_sizes(session, spec=spec, parameters=real_parameters)
        await validate_reference_duration_contracts(session, model_id=spec.id, parameters=real_parameters)
        if spec.id == "gemini-omni-video" and clean.get("video_list"):
            if trusted_seconds is None:
                raise RuntimeError("Gemini trusted duration resolution unexpectedly failed")
            seconds = trusted_seconds
            cost = (unit_price * Decimal(seconds)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return spec, clean, cost, seconds, unit_price

    @classmethod
    async def prepare_request(
        cls, session: AsyncSession, *, model_id: str, prompt: str,
        input_url: str | None = None, parameters: dict[str, Any] | None = None,
        billing_seconds: int | None = None,
    ) -> tuple[ModelSpec, dict[str, Any], Decimal, int | None, Decimal]:
        # Check the submitted value before routing/normalization can discard it,
        # then check the resolved model before billing or enqueueing new work.
        validate_generation_aspect_ratio(model_id, parameters)
        prepared = await cls._prepare_request_contract(
            session, model_id=model_id, prompt=prompt, input_url=input_url,
            parameters=parameters, billing_seconds=billing_seconds,
        )
        validate_generation_aspect_ratio(prepared[0].id, prepared[1])
        return prepared

    @classmethod
    def _generation_parameters(
        cls,
        *,
        clean: dict[str, Any],
        requested_model_id: str,
        spec: ModelSpec,
        provider_model: str,
        seconds: int | None,
        unit_price: Decimal,
        retail_cost_rox: Decimal,
        admin_free: bool,
        batch_id: uuid.UUID | None = None,
        batch_index: int = 1,
        batch_size: int = 1,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            **clean,
            "_requested_model_id": requested_model_id,
            "_auto_routed": spec.id != requested_model_id,
            "_auto_mode": "reference" if any(clean.get(key) for key in ("image_urls", "input_urls", "image_input", "image_url", "first_frame_url", "reference_image_urls", "video_urls", "video_url", "first_clip_url", "reference_video_urls", "reference_audio_urls")) else "text",
            "_model_id": spec.id,
            "_model_title": spec.title,
            "_model_family": spec.family,
            "_operation": spec.operation,
            "_media_type": spec.media_type,
            "_kie_model": spec.kie_model,
            "_provider_model": provider_model,
            "_billing_mode": spec.price_mode,
            "_billing_seconds": seconds,
            "_unit_price_rox": str(unit_price),
            "_retail_cost_rox": str(retail_cost_rox),
            "_admin_free": admin_free,
            **(
                {"_admin_free_generation": True, "_quoted_cost_rox": str(retail_cost_rox)}
                if admin_free
                else {}
            ),
        }
        if batch_id is not None and batch_size > 1:
            params.update(
                {
                    "_batch_id": str(batch_id),
                    "_batch_index": batch_index,
                    "_batch_size": batch_size,
                }
            )
        return params

    @classmethod
    async def create_many(
        cls,
        session: AsyncSession,
        redis: Redis,
        *,
        user_id: uuid.UUID,
        model_id: str,
        prompt: str = "",
        input_url: str | None = None,
        parameters: dict[str, Any] | None = None,
        billing_seconds: int | None = None,
        quantity: int = 1,
        source_feed_gen_id: uuid.UUID | None = None,
        parent_generation_id: uuid.UUID | None = None,
        action_type: str | None = None,
        generation_id: uuid.UUID | None = None,
        expected_cost_rox: Decimal | str | None = None,
        commit: bool = True,
        wake: bool = True,
    ) -> list[Generation]:
        requested = int(quantity)
        if requested < 1 or requested > MAX_GENERATION_QUANTITY:
            raise ValueError(f"Generation quantity must be between 1 and {MAX_GENERATION_QUANTITY}")
        if generation_id is not None and requested != 1:
            raise ValueError("Explicit generation_id is supported only for single generation requests")

        # Scope all create paths before reading measured Kling 4 metadata.
        scoped = model_id in {"kling-4.0", "kling-4.0-keyframe", "happywan"}
        info = session.info if scoped else {}
        previous_owner = info.get("current_user_id")
        if scoped:
            info["current_user_id"] = user_id
        try:
            spec, clean, retail_cost_rox, seconds, unit_price = await cls.prepare_request(
                session,
                model_id=model_id,
                prompt=prompt,
                input_url=input_url,
                parameters=parameters,
                billing_seconds=billing_seconds,
            )
        finally:
            if scoped:
                if previous_owner is None:
                    info.pop("current_user_id", None)
                else:
                    info["current_user_id"] = previous_owner

        provider_route, route_revision = await configured_route(session, spec.id, user_id=user_id)
        provider_route, provider_route_reason = select_kling4_route(
            spec.id, clean, provider_route,
        )

        billing = await BillingAccessService.decision(
            session,
            user_id=user_id,
            retail_cost=retail_cost_rox,
        )
        charge_rox = billing.effective_cost
        if expected_cost_rox is not None:
            expected = Decimal(str(expected_cost_rox)).quantize(Decimal("0.01"))
            if charge_rox.quantize(Decimal("0.01")) != expected:
                raise ValueError("Quote is no longer valid; request a fresh quote")
        total_charge_rox = (charge_rox * Decimal(requested)).quantize(Decimal("0.01"))

        # Admins are free, not unbounded: request/provider resource safety remains
        # active. Passing zero only removes spend accounting from the admission gate.
        await AbuseProtectionService.generation_rate(redis, user_id, amount=requested)
        await GenerationAdmissionService.enforce(
            session,
            user_id=user_id,
            next_cost=total_charge_rox,
            quantity=requested,
        )

        provider_model = cls._provider_model_snapshot(spec, clean)
        batch_id = uuid.uuid4() if requested > 1 else None
        generations: list[Generation] = []
        for index in range(1, requested + 1):
            generation_parameters = cls._generation_parameters(
                clean=clean,
                requested_model_id=model_id,
                spec=spec,
                provider_model=provider_model,
                seconds=seconds,
                unit_price=unit_price,
                retail_cost_rox=billing.retail_cost,
                admin_free=billing.admin_free,
                batch_id=batch_id,
                batch_index=index,
                batch_size=requested,
            )
            if provider_route_reason:
                generation_parameters["_provider_route_reason"] = provider_route_reason
            if provider_route:
                generation_parameters["_provider_route"] = list(provider_route)
                generation_parameters["_provider_route_index"] = 0
                generation_parameters["_provider_route_revision"] = route_revision
            generation = Generation(
                id=generation_id if generation_id is not None else uuid.uuid4(),
                user_id=user_id,
                kind=spec.operation,
                prompt=str(clean.get("prompt") or prompt or ""),
                input_url=input_url,
                cost_rox=charge_rox,
                provider=provider_route[0] if provider_route else "kie",
                parameters=generation_parameters,
                status="queued",
                source_feed_gen_id=source_feed_gen_id,
                parent_generation_id=parent_generation_id,
                action_type=action_type,
                publication_scope="private",
                is_public_feed=False,
                is_profile_visible=False,
                feed_prompt_visible=False if source_feed_gen_id else False,
                feed_references_visible=False if source_feed_gen_id else False,
            )
            session.add(generation)
            generations.append(generation)

        await session.flush()

        for generation in generations:
            GenerationOutboxService.add(session, generation.id)
            if charge_rox > 0:
                await WalletService.debit(
                    session,
                    user_id=user_id,
                    amount=charge_rox,
                    kind="generation",
                    reference_type="generation",
                    reference_id=str(generation.id),
                    idempotency_key=f"generation:{generation.id}:charge",
                )
            await enqueue_generation_progress(session, generation)
        if commit:
            await session.commit()

        if commit and wake:
            await cls.wake(redis, [generation.id for generation in generations])
        return generations

    @classmethod
    async def create(
        cls,
        session: AsyncSession,
        redis: Redis,
        *,
        user_id: uuid.UUID,
        model_id: str,
        prompt: str = "",
        input_url: str | None = None,
        parameters: dict[str, Any] | None = None,
        billing_seconds: int | None = None,
        source_feed_gen_id: uuid.UUID | None = None,
        parent_generation_id: uuid.UUID | None = None,
        action_type: str | None = None,
        generation_id: uuid.UUID | None = None,
        expected_cost_rox: Decimal | str | None = None,
        commit: bool = True,
        wake: bool = True,
    ) -> Generation:
        generations = await cls.create_many(
            session,
            redis,
            user_id=user_id,
            model_id=model_id,
            prompt=prompt,
            input_url=input_url,
            parameters=parameters,
            billing_seconds=billing_seconds,
            quantity=1,
            source_feed_gen_id=source_feed_gen_id,
            parent_generation_id=parent_generation_id,
            action_type=action_type,
            generation_id=generation_id,
            expected_cost_rox=expected_cost_rox,
            commit=commit,
            wake=wake,
        )
        return generations[0]
