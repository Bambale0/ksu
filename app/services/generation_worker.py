from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.db.models import Generation
from app.db.reliability_models import GenerationOutbox
from app.db.session import SessionFactory
from app.providers.neironych_submission import SNAPSHOT_KEY
from app.services.abuse_protection import (
    AbuseProtectionService,
    ProviderCircuitOpen,
    ResourcePolicyError,
)
from app.services.generation_provider import GenerationProviderService
from app.services.generation_provider_routing import switch_to_fallback
from app.services.generation_reliability import (
    MANUAL_REVIEW_STATUS,
    NEIRONYCH_MANUAL_REVIEW_KEY,
    GenerationOutboxService,
    utcnow,
)
from app.services.nexus_generation_provider import NexusGenerationProviderService
from app.services.neironych_generation_provider import NeironychGenerationProviderService
from app.services.neironych_reconciliation_policy import configured_neironych_reconciliation
from app.services.pinterest_quality_gate import PinterestRepeatQualityGate

logger = logging.getLogger(__name__)
_PROVIDER_NAMES = ("kie", "nexus", "neironych")


class GenerationWorkerService:
    @staticmethod
    def _protection_provider(generation: Generation, provider: str) -> str:
        # Protect slow synchronous images independently from accepted video jobs.
        # This is only a circuit namespace; never persist it as the real provider.
        if provider == "neironych" and (generation.parameters or {}).get("_model_id") in NeironychGenerationProviderService.IMAGE_MODEL_IDS:
            return AbuseProtectionService.NEIRONYCH_IMAGE_CIRCUIT
        return provider

    @staticmethod
    def _neironych_delay(generation: Generation | None = None) -> int:
        delay = settings.neironych_poll_seconds
        metadata = (generation.parameters or {}).get("_provider_response", {}) if generation else {}
        if metadata.get("provider") == "neironych" and metadata.get("retry_after") is not None:
            try:
                at = datetime.fromisoformat(metadata["at"])
                remaining = int(metadata["retry_after"]) - (utcnow() - at).total_seconds()
                delay = max(delay, math.ceil(remaining))
            except (TypeError, ValueError, KeyError):
                pass
        return delay

    @staticmethod
    def _unknown_submission_failure_reason(generation: Generation, provider: str) -> str:
        """Preserve a verified gateway response reason without treating 503 as safe to retry.

        No upstream payload, prompt, URL or request identifier is copied to the
        public error. The immutable provider snapshot and refund rules stay intact.
        """
        params = generation.parameters or {}
        response = params.get("_provider_response")
        if (
            provider == "neironych"
            and params.get("_model_id") in NeironychGenerationProviderService.IMAGE_MODEL_IDS
            and isinstance(response, dict)
            and response.get("provider") == "neironych"
            and response.get("error_code") == "provider_response_invalid"
            and response.get("http_status") == 503
        ):
            return "Не удалось получить корректный результат изображения. Попробуйте позже."
        return f"{provider} submission outcome remained unknown after worker interruption"

    @staticmethod
    def _provider_name(generation: Generation) -> str:
        stored = str(generation.provider or "").strip().lower()
        route = (generation.parameters or {}).get("_provider_route")
        if isinstance(route, list) and stored in {
            str(item).strip().lower() for item in route
        }:
            return stored
        # Existing work always stays on its persisted provider. New generations
        # receive an explicit route snapshot at admission, so provider migration
        # never silently reroutes pre-migration queued rows.
        if stored in _PROVIDER_NAMES:
            return stored
        return NexusGenerationProviderService.provider_name(generation)

    @classmethod
    async def process_one(cls, redis: Redis) -> bool:
        async with SessionFactory() as session:
            claim = await GenerationOutboxService.claim(session)
        if claim is None:
            return False

        async with SessionFactory() as session:
            generation = await session.get(Generation, claim.generation_id)
            if generation is None:
                await GenerationOutboxService.fail(
                    session,
                    claim.outbox_id,
                    "Generation row no longer exists",
                )
                return True

            if generation.status == "succeeded":
                await GenerationOutboxService.complete(session, claim.outbox_id)
                return True
            if generation.status == "failed":
                await GenerationOutboxService.fail(
                    session,
                    claim.outbox_id,
                    generation.error or "Generation failed",
                )
                return True

            if PinterestRepeatQualityGate.is_pending(generation):
                try:
                    outcome = await PinterestRepeatQualityGate.process_pending(
                        session,
                        redis,
                        generation,
                    )
                except ResourcePolicyError as exc:
                    await GenerationOutboxService.release(
                        session,
                        claim.outbox_id,
                        error=str(exc),
                        delay_seconds=exc.retry_after,
                    )
                    return True
                if outcome == "retry_generation":
                    await GenerationOutboxService.release(
                        session,
                        claim.outbox_id,
                        error="Pinterest quality gate scheduled one corrective retry",
                        delay_seconds=1,
                    )
                return True

            provider = cls._provider_name(generation)
            protection_provider = cls._protection_provider(generation, provider)
            if generation.external_id and generation.status in {"generating", "submitting"}:
                if provider == "nexus":
                    try:
                        refreshed = await NexusGenerationProviderService.sync_task(
                            session,
                            task_id=str(generation.external_id),
                            generation_id=generation.id,
                        )
                    except Exception as exc:
                        logger.exception("Nexus polling failed for %s", generation.id)
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error=f"Nexus polling failed: {exc}",
                            delay_seconds=max(1, settings.generation_worker_poll_seconds),
                        )
                        return True

                    # sync_task owns terminal outbox transitions and Pinterest
                    # quality-stage requeueing. Only a still-running Nexus task
                    # needs another short durable poll.
                    if refreshed is None:
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error="Nexus task could not be reconciled",
                            delay_seconds=max(1, settings.generation_worker_poll_seconds),
                        )
                    elif PinterestRepeatQualityGate.is_pending(refreshed):
                        return True
                    elif refreshed.status in {"succeeded", "failed"}:
                        return True
                    else:
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error="Nexus image task is still processing",
                            delay_seconds=max(1, settings.generation_worker_poll_seconds),
                        )
                    return True

                if provider == "neironych":
                    try:
                        refreshed = await NeironychGenerationProviderService.sync_video(
                            session,
                            request_id=str(generation.external_id),
                            generation_id=generation.id,
                        )
                    except Exception as exc:
                        logger.exception("Neironych polling failed for %s", generation.id)
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error=f"Neironych polling failed: {exc}",
                            delay_seconds=cls._neironych_delay(generation),
                        )
                        return True
                    if refreshed is None:
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error="Neironych task could not be reconciled",
                            delay_seconds=cls._neironych_delay(generation),
                        )
                    elif refreshed.status in {"succeeded", "failed"}:
                        return True
                    elif refreshed.status == "retry":
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error=f"Neironych fallback scheduled: {refreshed.provider}",
                            delay_seconds=1,
                        )
                    else:
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error="Neironych video task is still processing",
                            delay_seconds=cls._neironych_delay(generation),
                        )
                    return True

                if generation.action_type == "pinterest_repeat":
                    await GenerationOutboxService.complete_submission_stage(
                        session,
                        claim.outbox_id,
                        generation.id,
                    )
                else:
                    await GenerationOutboxService.complete(session, claim.outbox_id)
                return True

            if generation.status == "submitting" and generation.external_id is None:
                if provider == "neironych" and (generation.parameters or {}).get("_model_id") in NeironychGenerationProviderService.VIDEO_MODEL_IDS:
                    # Video POST is replayable with the original idempotency key.
                    # A worker interruption may have lost an accepted request ID.
                    params = dict(generation.parameters or {})
                    params["_submission_uncertain"] = True
                    params.setdefault("_submission_uncertain_at", generation.updated_at.isoformat())
                    generation.parameters = params
                    generation.status = "retry"
                    await session.commit()

            if generation.status == "submitting" and generation.external_id is None:
                params = dict(generation.parameters or {})
                # Keep the first uncertain timestamp across worker restarts and
                # idempotent replay attempts. updated_at is changed by recovery.
                first_unknown = generation.updated_at
                raw_start = params.get("_submission_uncertain_at")
                if isinstance(raw_start, str):
                    try:
                        candidate = datetime.fromisoformat(raw_start)
                        if candidate.tzinfo is not None:
                            first_unknown = candidate
                    except ValueError:
                        pass
                now = utcnow()
                age = now - first_unknown
                image_replay = (
                    provider == "neironych"
                    and params.get("_model_id") in NeironychGenerationProviderService.IMAGE_MODEL_IDS
                    and isinstance(params.get(SNAPSHOT_KEY), dict)
                )
                if image_replay and age.total_seconds() < settings.generation_submission_unknown_timeout_seconds:
                    # Neironych associates this immutable body and key with a
                    # single upstream attempt. A completed result is replayed,
                    # an in-flight submission is rejected as 409; neither starts
                    # a second paid generation. No fallback on this path.
                    raw_next = params.get("_neironych_image_recovery_next_at")
                    next_at = None
                    if isinstance(raw_next, str):
                        try:
                            next_at = datetime.fromisoformat(raw_next)
                            if next_at.tzinfo is None:
                                next_at = None
                        except ValueError:
                            pass
                    if next_at is None or next_at <= now:
                        params["_submission_uncertain"] = True
                        params.setdefault("_submission_uncertain_at", first_unknown.isoformat())
                        params["_neironych_image_recovery_next_at"] = (
                            now + timedelta(seconds=max(30, settings.neironych_poll_seconds))
                        ).isoformat()
                        generation.parameters = params
                        generation.status = "retry"
                        await session.commit()

            if generation.status == "submitting" and generation.external_id is None:
                if age.total_seconds() >= settings.generation_submission_unknown_timeout_seconds:
                    message = cls._unknown_submission_failure_reason(generation, provider)
                    await GenerationProviderService.fail_and_refund(session, generation.id, message)
                    await GenerationOutboxService.fail(session, claim.outbox_id, message)
                else:
                    await GenerationOutboxService.release(
                        session,
                        claim.outbox_id,
                        error=f"Waiting for recovery of uncertain {provider} submission",
                        delay_seconds=min(30, settings.generation_worker_poll_seconds * 3),
                    )
                return True

            if generation.status not in {"queued", "retry"}:
                await GenerationOutboxService.complete(session, claim.outbox_id)
                return True

            uncertain_at = (generation.parameters or {}).get("_submission_uncertain_at")
            if provider == "neironych" and uncertain_at:
                elapsed = (utcnow() - datetime.fromisoformat(uncertain_at)).total_seconds()
                if elapsed >= settings.generation_submission_unknown_timeout_seconds:
                    await GenerationProviderService.fail_and_refund(
                        session, generation.id, "Neironych submission outcome could not be recovered",
                    )
                    return True

            try:
                await AbuseProtectionService.provider_submission_gate(redis, protection_provider)
            except ProviderCircuitOpen as exc:
                # An accepted paid Neironych request may still finish during an
                # outage. Never spend on Nexus/Kie when replaying its frozen key.
                if provider == "neironych" and (generation.parameters or {}).get("_submission_uncertain"):
                    await GenerationOutboxService.release(
                        session, claim.outbox_id,
                        error="Waiting for original Neironych image request reconciliation",
                        delay_seconds=exc.retry_after,
                    )
                    return True
                if provider in {"neironych", "nexus", "kie"}:
                    fallback = await switch_to_fallback(
                        session,
                        generation.id,
                        reason=str(exc),
                        expected_provider=provider,
                    )
                    if fallback is not None:
                        await GenerationOutboxService.release(
                            session,
                            claim.outbox_id,
                            error=f"{provider} circuit fallback scheduled: {fallback.provider}",
                            delay_seconds=1,
                        )
                        return True
                await GenerationOutboxService.release(
                    session,
                    claim.outbox_id,
                    error=str(exc),
                    delay_seconds=exc.retry_after,
                )
                return True
            except ResourcePolicyError as exc:
                await GenerationOutboxService.release(
                    session,
                    claim.outbox_id,
                    error=str(exc),
                    delay_seconds=exc.retry_after,
                )
                return True

            try:
                if provider == "nexus":
                    result = await NexusGenerationProviderService.submit(session, generation.id)
                elif provider == "neironych":
                    result = await NeironychGenerationProviderService.submit(session, generation.id)
                else:
                    result = await GenerationProviderService.submit_kie(session, generation.id)
            except Exception as exc:
                if AbuseProtectionService.availability_failure(exc):
                    await AbuseProtectionService.record_provider_failure(redis, protection_provider)
                logger.exception("%s generation submission failed: %s", provider, generation.id)
                refreshed = await session.get(Generation, generation.id)
                if refreshed is None:
                    await GenerationOutboxService.fail(
                        session,
                        claim.outbox_id,
                        "Generation disappeared after provider submission error",
                    )
                elif refreshed.status == "succeeded":
                    await GenerationOutboxService.complete(session, claim.outbox_id)
                elif refreshed.status == "failed":
                    await GenerationOutboxService.fail(session, claim.outbox_id, str(exc))
                elif refreshed.status == "submitting" and refreshed.external_id is None:
                    await GenerationOutboxService.release(
                        session,
                        claim.outbox_id,
                        error=f"Waiting for recovery of uncertain {provider} submission",
                        delay_seconds=min(30, settings.generation_worker_poll_seconds * 3),
                    )
                elif claim.attempts >= settings.generation_submission_max_attempts:
                    message = f"Generation submission retries exhausted: {exc}"
                    await GenerationProviderService.fail_and_refund(session, generation.id, message)
                    await GenerationOutboxService.fail(session, claim.outbox_id, message)
                else:
                    await GenerationOutboxService.release(
                        session,
                        claim.outbox_id,
                        error=str(exc),
                    )
                return True

            # A service may handle 503/timeout by returning an uncertain row.
            # This is not a successful upstream operation and must not reset
            # the provider circuit breaker for unrelated new requests.
            response = (result.parameters or {}).get("_provider_response", {})
            if provider == "neironych" and response.get("http_status") in {429, 500, 502, 503, 504}:
                await AbuseProtectionService.record_provider_failure(redis, protection_provider)
            elif result.status in {"generating", "succeeded"} and not result.error:
                await AbuseProtectionService.record_provider_success(redis, protection_provider)
            elif provider == "neironych" and (result.parameters or {}).get("_submission_uncertain"):
                await AbuseProtectionService.record_provider_failure(redis, protection_provider)
            if result.status == "failed":
                await GenerationOutboxService.fail(
                    session,
                    claim.outbox_id,
                    result.error or "Generation failed",
                )
            elif result.external_id or result.status in {"generating", "succeeded"}:
                if provider == "nexus" and result.status != "succeeded":
                    await GenerationOutboxService.release(
                        session,
                        claim.outbox_id,
                        error="Nexus task submitted; polling result",
                        delay_seconds=max(1, settings.generation_worker_poll_seconds),
                    )
                elif provider == "neironych" and result.status != "succeeded":
                    await GenerationOutboxService.release(
                        session,
                        claim.outbox_id,
                        error="Neironych task submitted; polling result",
                        delay_seconds=cls._neironych_delay(result),
                    )
                elif result.action_type == "pinterest_repeat":
                    await GenerationOutboxService.complete_submission_stage(
                        session,
                        claim.outbox_id,
                        result.id,
                    )
                else:
                    await GenerationOutboxService.complete(session, claim.outbox_id)
            else:
                await GenerationOutboxService.release(
                    session,
                    claim.outbox_id,
                    error=f"Unexpected post-submit state: {result.status}",
                    delay_seconds=cls._neironych_delay(result) if provider == "neironych" else None,
                )
            return True

    @classmethod
    async def recovery_once(cls) -> None:
        """Repair queue gaps and reconcile stale/expired provider tasks."""

        async with SessionFactory() as session:
            repaired = await GenerationOutboxService.ensure_missing(
                session,
                limit=settings.generation_recovery_batch_size,
            )
            if repaired:
                logger.warning("Recovered %s queued generations without outbox rows", repaired)

        await cls._expire_unknown_submissions()
        await cls._expire_stuck_generations()
        await cls._park_expired_neironych_reconciliation()
        await cls._reconcile_stale_generating()

    @classmethod
    async def _expire_unknown_submissions(cls) -> None:
        cutoff = utcnow() - timedelta(seconds=settings.generation_submission_unknown_timeout_seconds)
        async with SessionFactory() as session:
            ids = list(
                (
                    await session.scalars(
                        select(Generation.id)
                        .where(
                            Generation.provider.in_(_PROVIDER_NAMES),
                            Generation.status == "submitting",
                            Generation.external_id.is_(None),
                            Generation.updated_at < cutoff,
                        )
                        .order_by(Generation.updated_at.asc())
                        .limit(settings.generation_recovery_batch_size)
                    )
                ).all()
            )

        for generation_id in ids:
            async with SessionFactory() as session:
                generation = await session.get(Generation, generation_id)
                if (
                    generation is None
                    or generation.provider not in _PROVIDER_NAMES
                    or generation.status != "submitting"
                    or generation.external_id is not None
                    or generation.updated_at >= cutoff
                ):
                    continue
                message = f"{generation.provider} submission outcome timed out before task id was persisted"
                await GenerationProviderService.fail_and_refund(session, generation.id, message)

    @staticmethod
    def _provider_started_at(generation: Generation) -> datetime:
        raw = (generation.parameters or {}).get("_provider_submitted_at")
        if isinstance(raw, str) and raw.strip():
            try:
                value = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone.utc)
                return value.astimezone(timezone.utc)
            except ValueError:
                logger.warning(
                    "Generation %s has invalid _provider_submitted_at=%r",
                    generation.id,
                    raw,
                )

        created_at = generation.created_at
        if created_at.tzinfo is None:
            return created_at.replace(tzinfo=timezone.utc)
        return created_at.astimezone(timezone.utc)

    @classmethod
    async def _expire_stuck_generations(cls) -> None:
        hard_timeout = max(0, int(settings.generation_hard_timeout_seconds))
        if hard_timeout <= 0:
            return

        cutoff = utcnow() - timedelta(seconds=hard_timeout)
        async with SessionFactory() as session:
            tasks = list(
                (
                    await session.execute(
                        select(Generation.id, Generation.external_id, Generation.provider)
                        .where(
                            Generation.provider.in_(_PROVIDER_NAMES),
                            Generation.status.in_(("generating", "submitting")),
                            Generation.external_id.is_not(None),
                            Generation.parameters["_reconciliation_required"]
                            .as_boolean()
                            .is_not(True),
                            Generation.created_at < cutoff,
                        )
                        .order_by(Generation.created_at.asc())
                        .limit(settings.generation_recovery_batch_size)
                    )
                ).all()
            )

        for generation_id, external_id, provider in tasks:
            async with SessionFactory() as session:
                generation = await session.scalar(
                    select(Generation)
                    .where(Generation.id == generation_id)
                    .with_for_update()
                )
                if (
                    generation is None
                    or generation.provider != provider
                    or generation.status not in {"generating", "submitting"}
                    or generation.external_id != external_id
                ):
                    continue
                if cls._provider_started_at(generation) >= cutoff:
                    continue
                params = dict(generation.parameters or {})
                if params.get("_reconciliation_required"):
                    continue
                now = utcnow()
                params["_reconciliation_required"] = True
                params["_reconciliation_reason"] = "hard_timeout"
                params["_reconciliation_started_at"] = now.isoformat()
                generation.parameters = params
                generation.status = "generating"
                generation.error = (
                    "Provider task exceeded the local hard lifetime; durable "
                    "reconciliation continues without resubmission or refund."
                )
                generation.updated_at = now
                await session.commit()
                logger.warning(
                    "generation_reconciliation_started generation=%s provider=%s "
                    "reason=hard_timeout task_bound=true",
                    generation.id,
                    generation.provider,
                )

    @classmethod
    async def _park_expired_neironych_reconciliation(cls) -> None:
        now = utcnow()
        async with SessionFactory() as session:
            try:
                policy = await configured_neironych_reconciliation(session)
            except (SQLAlchemyError, ValidationError):
                # If an override cannot be read, defer parking rather than silently
                # using a potentially shorter bootstrap budget for existing work.
                logger.warning("generation_reconciliation_policy_unavailable provider=neironych")
                return
            cutoff = now - timedelta(seconds=policy.max_age_seconds)
            # hard_timeout writes this timestamp as normalized UTC ISO 8601.
            rows = (
                await session.scalars(
                    select(Generation)
                    .where(
                        Generation.provider == "neironych",
                        Generation.status == "generating",
                        Generation.external_id.is_not(None),
                        Generation.parameters["_reconciliation_reason"].as_string() == "hard_timeout",
                        Generation.parameters["_reconciliation_required"].as_boolean().is_(True),
                        Generation.parameters[NEIRONYCH_MANUAL_REVIEW_KEY].as_boolean().is_not(True),
                        Generation.parameters["_reconciliation_started_at"].as_string() <= cutoff.isoformat(),
                    )
                    .order_by(Generation.parameters["_reconciliation_started_at"].as_string(), Generation.id)
                    .limit(settings.generation_recovery_batch_size)
                    .with_for_update(skip_locked=True)
                )
            ).all()

            parked_ids = []
            for generation in rows:
                # Match provider finalization's lock order (generation, then outbox).
                outbox = await session.scalar(
                    select(GenerationOutbox)
                    .where(GenerationOutbox.generation_id == generation.id)
                    .with_for_update()
                )
                generation.parameters = {
                    **(generation.parameters or {}),
                    NEIRONYCH_MANUAL_REVIEW_KEY: True,
                    "_neironych_manual_review_at": now.isoformat(),
                }
                generation.error = "Provider outcome needs manual reconciliation; no generation was resubmitted."
                if outbox is not None and outbox.status in {"pending", "processing"}:
                    outbox.status = MANUAL_REVIEW_STATUS
                    outbox.lease_until = None
                    outbox.last_error = "Provider outcome requires manual reconciliation"
                parked_ids.append(generation.id)

            await session.commit()
        for generation_id in parked_ids:
            logger.warning(
                "generation_reconciliation_parked generation=%s provider=neironych reason=age_budget",
                generation_id,
            )

    @classmethod
    async def _reconcile_stale_generating(cls) -> None:
        cutoff = utcnow() - timedelta(seconds=settings.generation_reconcile_stale_seconds)
        async with SessionFactory() as session:
            tasks = list(
                (
                    await session.execute(
                        select(Generation.id, Generation.external_id, Generation.provider)
                        .where(
                            Generation.provider.in_(_PROVIDER_NAMES),
                            Generation.status == "generating",
                            Generation.external_id.is_not(None),
                            Generation.updated_at < cutoff,
                            Generation.parameters[NEIRONYCH_MANUAL_REVIEW_KEY].as_boolean().is_not(True),
                        )
                        .order_by(Generation.updated_at.asc())
                        .limit(settings.generation_recovery_batch_size)
                    )
                ).all()
            )

        for generation_id, external_id, provider in tasks:
            if not external_id:
                continue
            async with SessionFactory() as session:
                try:
                    if provider == "nexus":
                        await NexusGenerationProviderService.sync_task(
                            session,
                            task_id=str(external_id),
                            generation_id=generation_id,
                        )
                    elif provider == "neironych":
                        await NeironychGenerationProviderService.sync_video(
                            session,
                            request_id=str(external_id),
                            generation_id=generation_id,
                        )
                    else:
                        await GenerationProviderService.sync_kie_task(
                            session,
                            task_id=str(external_id),
                            generation_id=generation_id,
                        )
                except Exception:
                    logger.exception("%s reconciliation failed for %s", provider, generation_id)
