import asyncio
import random
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from redis.exceptions import RedisError
from sqlalchemy import select

from app.services import generation_worker as generation_worker_module
from app.core.config import settings
from app.db.models import AdminAccount, Generation, User, Wallet
from app.db.reliability_models import GenerationOutbox
from app.db.session import SessionFactory
from app.providers.kie import KieTask
from app.services.generation_provider import GenerationProviderService
from app.services.generation_reliability import GenerationOutboxService, retry_delay_seconds
from app.services.generation_worker import GenerationWorkerService
from app.services.generations import GenerationService
from app.services.wallet import WalletService


class BrokenWakeRedis:
    """Limiter works, but the post-commit best-effort wake signal fails."""

    async def eval(self, *_args: object, **_kwargs: object) -> list[int]:
        return [1, 60]

    async def rpush(self, *_args: object, **_kwargs: object) -> int:
        raise RedisError("redis unavailable after admission")


async def _create_user_with_wallet(first_name: str) -> tuple[User, Wallet]:
    async with SessionFactory() as session:
        user = User(
            telegram_id=random.randint(5_000_000_000_000, 8_999_999_999_999),
            first_name=first_name,
        )
        session.add(user)
        await session.flush()
        wallet = await WalletService.ensure_wallet(session, user.id)
        await session.commit()
        return user, wallet


@pytest.mark.asyncio
async def test_generation_create_is_durable_when_redis_wakeup_fails() -> None:
    async with SessionFactory() as session:
        user = User(
            telegram_id=random.randint(2_000_000_000_000, 2_999_999_999_999),
            first_name="Outbox",
        )
        session.add(user)
        await session.flush()
        await WalletService.ensure_wallet(session, user.id)
        await WalletService.credit(
            session,
            user_id=user.id,
            amount=Decimal("100"),
            kind="test_credit",
            idempotency_key=f"reliability-credit:{user.id}",
        )
        await session.commit()

        generation = await GenerationService.create(
            session,
            BrokenWakeRedis(),  # type: ignore[arg-type]
            user_id=user.id,
            model_id="nano-banana-pro",
            prompt="durable task",
        )

        outbox = await session.scalar(
            select(GenerationOutbox).where(GenerationOutbox.generation_id == generation.id)
        )
        wallet = await session.get(Wallet, user.id)
        assert outbox is not None
        assert outbox.status == "pending"
        assert wallet is not None
        assert generation.cost_rox == Decimal("20.00")
        assert wallet.balance == Decimal("80.00")
        assert generation.provider == "nexus"
        assert generation.parameters["_provider_route"] == ["nexus", "neironych", "kie"]
        assert generation.parameters["_provider_route_index"] == 0

        await GenerationOutboxService.mark_generation_terminal(
            session,
            generation.id,
            failed=False,
        )


@pytest.mark.asyncio
async def test_generation_create_accepts_explicit_generation_id_through_trusted_media_wrapper() -> None:
    async with SessionFactory() as session:
        user = User(
            telegram_id=random.randint(2_100_000_000_000, 2_199_999_999_999),
            first_name="Explicit generation id",
        )
        session.add(user)
        await session.flush()
        await WalletService.ensure_wallet(session, user.id)
        await WalletService.credit(
            session,
            user_id=user.id,
            amount=Decimal("100"),
            kind="test_credit",
            idempotency_key=f"explicit-generation-id-credit:{user.id}",
        )
        await session.commit()

        expected_id = uuid.uuid4()
        generation = await GenerationService.create(
            session,
            BrokenWakeRedis(),  # type: ignore[arg-type]
            user_id=user.id,
            model_id="nano-banana-pro",
            prompt="pinterest repeat compatible create",
            generation_id=expected_id,
        )

        assert generation.id == expected_id
        await GenerationOutboxService.mark_generation_terminal(
            session,
            generation.id,
            failed=False,
        )


@pytest.mark.asyncio
async def test_active_admin_generates_without_wallet_charge(monkeypatch: pytest.MonkeyPatch) -> None:
    async with SessionFactory() as session:
        user = User(
            telegram_id=random.randint(9_000_000_000_000, 9_999_999_999_999),
            first_name="Free admin",
        )
        session.add(user)
        await session.flush()
        monkeypatch.setattr(settings, "admin_bootstrap_telegram_ids", "")
        session.add(AdminAccount(user_id=user.id, role="admin", is_active=True))
        await WalletService.ensure_wallet(session, user.id)
        await session.commit()

        generation = await GenerationService.create(
            session,
            BrokenWakeRedis(),  # type: ignore[arg-type]
            user_id=user.id,
            model_id="nano-banana-pro",
            prompt="admin free task",
        )

        wallet = await session.get(Wallet, user.id)
        assert generation.cost_rox == Decimal("0.00")
        assert generation.parameters["_admin_free_generation"] is True
        assert generation.parameters["_quoted_cost_rox"] == "20.00"
        assert wallet is not None
        assert wallet.balance == Decimal("0.00")


@pytest.mark.asyncio
async def test_outbox_claim_is_leased_and_reclaimable() -> None:
    async with SessionFactory() as session:
        user = User(
            telegram_id=random.randint(3_000_000_000_000, 3_999_999_999_999),
            first_name="Lease",
        )
        session.add(user)
        await session.flush()
        generation = Generation(
            user_id=user.id,
            kind="text_to_image",
            status="queued",
            prompt="lease",
            cost_rox=Decimal("1"),
            provider="kie",
            parameters={"_model_id": "nano-banana"},
        )
        session.add(generation)
        await session.commit()

        repaired = await GenerationOutboxService.ensure_missing(session)
        assert repaired >= 1
        row = await session.scalar(
            select(GenerationOutbox).where(GenerationOutbox.generation_id == generation.id)
        )
        assert row is not None
        row.created_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
        row.updated_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
        await session.commit()

        claim = await GenerationOutboxService.claim(session)
        assert claim is not None
        assert claim.generation_id == generation.id
        assert claim.attempts == 1

        await GenerationOutboxService.release(
            session,
            claim.outbox_id,
            error="retry me",
            delay_seconds=1,
        )
        row = await session.get(GenerationOutbox, claim.outbox_id)
        assert row is not None
        assert row.status == "pending"
        assert row.lease_until is None
        assert row.last_error == "retry me"

        await GenerationOutboxService.mark_generation_terminal(
            session,
            generation.id,
            failed=False,
        )


@pytest.mark.asyncio
async def test_kie_callback_can_bind_task_after_worker_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeKieClient:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def aclose(self) -> None:
            pass

        async def get_task(self, task_id: str) -> KieTask:
            return KieTask(
                task_id=task_id,
                state="success",
                result_urls=["https://example.invalid/result.png"],
            )

    monkeypatch.setattr("app.services.generation_provider.KieClient", FakeKieClient)

    async with SessionFactory() as session:
        user = User(
            telegram_id=random.randint(4_000_000_000_000, 4_999_999_999_999),
            first_name="Callback",
        )
        session.add(user)
        await session.flush()
        generation = Generation(
            user_id=user.id,
            kind="text_to_image",
            status="submitting",
            prompt="callback",
            cost_rox=Decimal("1"),
            provider="kie",
            parameters={"_model_id": "nano-banana"},
        )
        session.add(generation)
        await session.flush()
        GenerationOutboxService.add(session, generation.id)
        await session.commit()

        recovered = await GenerationProviderService.sync_kie_task(
            session,
            task_id="task_recovered",
            generation_id=generation.id,
        )
        assert recovered is not None
        assert recovered.external_id == "task_recovered"
        assert recovered.status == "succeeded"
        assert recovered.result_url == "https://example.invalid/result.png"
        assert recovered.parameters.get("_provider_submitted_at")

        outbox = await session.scalar(
            select(GenerationOutbox).where(GenerationOutbox.generation_id == generation.id)
        )
        assert outbox is not None
        assert outbox.status == "completed"


@pytest.mark.asyncio
async def test_failed_generation_stays_terminal_after_late_success_and_refunds_once() -> None:
    user, _ = await _create_user_with_wallet("Terminal")

    async with SessionFactory() as session:
        generation = Generation(
            user_id=user.id,
            kind="text_to_image",
            status="generating",
            prompt="late callback",
            cost_rox=Decimal("7"),
            provider="kie",
            external_id="task_late_success",
            parameters={"_model_id": "nano-banana"},
        )
        session.add(generation)
        await session.flush()
        GenerationOutboxService.add(session, generation.id)
        await session.commit()

        await GenerationProviderService.fail_and_refund(session, generation.id, "provider failed")
        await GenerationProviderService.fail_and_refund(session, generation.id, "duplicate failure")
        await GenerationProviderService.apply_kie_task(
            session,
            generation,
            KieTask(
                task_id="task_late_success",
                state="success",
                result_urls=["https://example.invalid/late.png"],
            ),
        )
        await session.refresh(generation)

        wallet = await session.get(Wallet, user.id)
        outbox = await session.scalar(
            select(GenerationOutbox).where(GenerationOutbox.generation_id == generation.id)
        )
        assert generation.status == "failed"
        assert generation.result_url is None
        assert wallet is not None
        assert wallet.balance == Decimal("7")
        assert outbox is not None
        assert outbox.status == "failed"


@pytest.mark.asyncio
async def test_kie_success_without_results_remains_recoverable() -> None:
    user, _ = await _create_user_with_wallet("EmptyResult")

    async with SessionFactory() as session:
        generation = Generation(
            user_id=user.id,
            kind="text_to_image",
            status="generating",
            prompt="empty result",
            cost_rox=Decimal("2"),
            provider="kie",
            external_id="task_empty_result",
            parameters={"_model_id": "nano-banana"},
        )
        session.add(generation)
        await session.commit()

        await GenerationProviderService.apply_kie_task(
            session,
            generation,
            KieTask(
                task_id="task_empty_result",
                state="success",
                result_urls=[],
            ),
        )
        await session.refresh(generation)

        wallet = await session.get(Wallet, user.id)
        assert generation.status == "generating"
        assert generation.result_url is None
        assert generation.error is not None
        assert "without result URLs" in generation.error
        assert wallet is not None
        assert wallet.balance == Decimal("0")


@pytest.mark.asyncio
async def test_uncertain_create_task_timeout_does_not_refund_or_resubmit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TimeoutKieClient:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def aclose(self) -> None:
            pass

        async def create_task(self, **_kwargs: object) -> str:
            request = httpx.Request("POST", "https://api.kie.ai/api/v1/jobs/createTask")
            raise httpx.ReadTimeout("provider response timed out", request=request)

    monkeypatch.setattr("app.services.generation_provider.KieClient", TimeoutKieClient)
    user, _ = await _create_user_with_wallet("Uncertain")

    async with SessionFactory() as session:
        generation = Generation(
            user_id=user.id,
            kind="text_to_image",
            status="queued",
            prompt="uncertain submit",
            cost_rox=Decimal("5"),
            provider="kie",
            parameters={"_model_id": "nano-banana"},
        )
        session.add(generation)
        await session.commit()

        with pytest.raises(httpx.ReadTimeout):
            await GenerationProviderService.submit_kie(session, generation.id)
        await session.refresh(generation)

        wallet = await session.get(Wallet, user.id)
        assert generation.status == "submitting"
        assert generation.external_id is None
        assert generation.parameters.get("_submission_uncertain") is True
        assert generation.parameters.get("_submission_uncertain_at")
        assert wallet is not None
        assert wallet.balance == Decimal("0")


def test_submission_error_disposition_distinguishes_retryable_and_ambiguous_http() -> None:
    request = httpx.Request("POST", "https://api.kie.ai/api/v1/jobs/createTask")

    rate_limited = httpx.HTTPStatusError(
        "rate limited",
        request=request,
        response=httpx.Response(429, request=request),
    )
    validation = httpx.HTTPStatusError(
        "validation failed",
        request=request,
        response=httpx.Response(422, request=request),
    )
    provider_error = httpx.HTTPStatusError(
        "provider error",
        request=request,
        response=httpx.Response(500, request=request),
    )

    assert GenerationProviderService._submission_error_disposition(rate_limited) == "retryable"
    assert GenerationProviderService._submission_error_disposition(validation) == "permanent"
    assert GenerationProviderService._submission_error_disposition(provider_error) == "uncertain"


@pytest.mark.asyncio
async def test_generation_hard_timeout_reconciles_accepted_task_without_refund(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "generation_hard_timeout_seconds", 60)
    old_user, _ = await _create_user_with_wallet("HardTimeoutOld")
    recent_user, _ = await _create_user_with_wallet("HardTimeoutRecent")

    old_started = datetime.now(timezone.utc) - timedelta(minutes=5)
    recent_started = datetime.now(timezone.utc)
    old_created = datetime.now(timezone.utc) - timedelta(hours=1)

    async with SessionFactory() as session:
        expired = Generation(
            user_id=old_user.id,
            kind="text_to_video",
            status="generating",
            prompt="expired",
            cost_rox=Decimal("3"),
            provider="neironych",
            external_id="task_hard_expired",
            parameters={
                "_model_id": "seedance-2.5",
                "_provider_route": ["neironych", "nexus"],
                "_provider_route_index": 0,
                "_provider_submitted_at": old_started.isoformat(),
            },
        )
        recent = Generation(
            user_id=recent_user.id,
            kind="text_to_image",
            status="generating",
            prompt="recent provider submit",
            cost_rox=Decimal("4"),
            provider="kie",
            external_id="task_hard_recent",
            parameters={
                "_model_id": "nano-banana",
                "_provider_submitted_at": recent_started.isoformat(),
            },
        )
        session.add_all([expired, recent])
        await session.flush()
        expired.created_at = old_created
        recent.created_at = old_created
        await session.commit()
        expired_id = expired.id
        recent_id = recent.id

    await GenerationWorkerService._expire_stuck_generations()

    async with SessionFactory() as session:
        expired = await session.get(Generation, expired_id)
        recent = await session.get(Generation, recent_id)
        expired_wallet = await session.get(Wallet, old_user.id)
        recent_wallet = await session.get(Wallet, recent_user.id)

        assert expired is not None
        assert expired.status == "generating"
        assert expired.error is not None
        assert "reconciliation" in expired.error.lower()
        assert expired.parameters.get("_reconciliation_required") is True
        assert expired.parameters.get("_reconciliation_reason") == "hard_timeout"
        assert expired.parameters.get("_reconciliation_started_at")
        assert expired.provider == "neironych"
        assert expired.parameters.get("_provider_route_index") == 0
        assert expired_wallet is not None
        assert expired_wallet.balance == Decimal("0")

        assert recent is not None
        assert recent.status == "generating"
        assert recent_wallet is not None
        assert recent_wallet.balance == Decimal("0")

        reconciliation_started_at = expired.parameters["_reconciliation_started_at"]

    await GenerationWorkerService._expire_stuck_generations()

    async with SessionFactory() as session:
        expired = await session.get(Generation, expired_id)
        expired_wallet = await session.get(Wallet, old_user.id)
        assert expired is not None
        assert expired.parameters["_reconciliation_started_at"] == reconciliation_started_at
        assert expired_wallet is not None
        assert expired_wallet.balance == Decimal("0")




@pytest.mark.asyncio
async def test_neironych_reconciliation_policy_is_validated_and_audited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import ValidationError

    from app.services.admin_policy import AdminPolicyError
    from app.services.admin_runtime import AdminRuntimeService
    from app.services.neironych_reconciliation_policy import (
        NeironychReconciliationPolicy,
        configured_neironych_reconciliation,
    )

    monkeypatch.setattr(settings, "neironych_generation_reconcile_max_age_seconds", 86400)
    for invalid in (3599, 604801, "86400"):
        with pytest.raises(ValidationError):
            NeironychReconciliationPolicy.model_validate({"max_age_seconds": invalid})

    user, _ = await _create_user_with_wallet("Reconciliation policy administrator")
    async with SessionFactory() as session:
        admin = AdminAccount(user_id=user.id, role="owner", is_active=True)
        session.add(admin)
        await session.flush()
        before = await configured_neironych_reconciliation(session)
        assert before.max_age_seconds == 86400
        request = NeironychReconciliationPolicy(max_age_seconds=7200, revision=before.revision)
        key = str(uuid.uuid4())

        def update(*, confirmed, step_up_valid):
            return AdminRuntimeService.set_neironych_reconciliation(
                session, admin=admin, requested=request, idempotency_key=key,
                request_id=str(uuid.uuid4()), confirmed=confirmed, step_up_valid=step_up_valid,
            )

        with pytest.raises(AdminPolicyError):
            await update(confirmed=False, step_up_valid=True)
        with pytest.raises(AdminPolicyError):
            await update(confirmed=True, step_up_valid=False)

        result, replayed = await update(confirmed=True, step_up_valid=True)
        assert not replayed and result == {"max_age_seconds": 7200, "revision": before.revision + 1}
        assert (await configured_neironych_reconciliation(session)).model_dump() == result
        assert await update(confirmed=True, step_up_valid=True) == (result, True)
        await session.rollback()


@pytest.mark.asyncio
async def test_old_accepted_neironych_job_is_parked_without_spending_and_allows_late_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db.models import WalletTransaction
    from app.services.generation_reliability import MANUAL_REVIEW_STATUS, NEIRONYCH_MANUAL_REVIEW_KEY
    from app.services.media_assets import MediaAssetService
    from app.services.neironych_generation_provider import NeironychGenerationProviderService

    user, _ = await _create_user_with_wallet("Reconciliation budget")
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(settings, "neironych_generation_reconcile_max_age_seconds", 3600)
    monkeypatch.setattr(settings, "neironych_poll_seconds", 0)

    async with SessionFactory() as session:
        generations = []
        for provider, model, elapsed in [("neironych", "seedance-2.5", 1810), ("neironych", "happywan", 3000), ("kie", "seedance-2.5", 1810)]:
            g = Generation(
                user_id=user.id,
                kind="text_to_video",
                status="generating",
                prompt="synthetic fixture",
                cost_rox=Decimal("3"),
                provider=provider,
                external_id=str(uuid.uuid4()),
                parameters={
                    "_model_id": model,
                    "_provider_submitted_at": (now - timedelta(seconds=elapsed)).isoformat(),
                },
            )
            generations.append(g)
            session.add(g)
        await session.flush()
        outbox = [GenerationOutboxService.add(session, g.id) for g in generations]
        await session.flush()
        target, fresh, other = [(g.id, g.external_id, o.id) for g, o in zip(generations, outbox)]
        outbox[0].status = "processing"
        outbox[0].lease_until = now + timedelta(seconds=60)
        await session.commit()

    calls = []
    state = "expired"

    class Client:
        def __init__(self, *_args):
            pass

        async def get_video(self, request_id):
            calls.append(("get", request_id))
            return state, "upstream timeout" if state == "expired" else None, {}

        async def download_content_to(self, request_id, path, *, max_bytes):
            calls.append(("download", request_id))
            path.write_bytes(b"fixture video")
            return "video/mp4"

        async def aclose(self):
            pass

    async def persist_asset(*args, **kwargs):
        calls.append(("persist", None))
        return object()

    monkeypatch.setattr("app.services.neironych_generation_provider.NeironychVideoClient", Client)
    monkeypatch.setattr(MediaAssetService, "persist_ready_local_file", persist_asset)
    monkeypatch.setattr(MediaAssetService, "public_view", lambda asset: {"url": "https://example.test/fixture.mp4"})

    gid, external_id, outbox_id = target
    # The first due read after 30 minutes is the last automatic GET.
    async with SessionFactory() as session:
        await NeironychGenerationProviderService.sync_video(session, request_id=external_id, generation_id=gid)
        assert calls == [("get", external_id)]
    async with SessionFactory() as session:
        await GenerationOutboxService.release(session, outbox_id, error="late worker release")
        parked = await session.get(Generation, gid)
        queue = await session.get(GenerationOutbox, outbox_id)
        assert parked.status == "generating" and parked.parameters[NEIRONYCH_MANUAL_REVIEW_KEY]
        assert queue.status == MANUAL_REVIEW_STATUS and queue.lease_until is None
        for other_gid, _, other_outbox_id in (fresh, other):
            assert not (await session.get(Generation, other_gid)).parameters.get(NEIRONYCH_MANUAL_REVIEW_KEY)
            assert (await session.get(GenerationOutbox, other_outbox_id)).status == "pending"

    async with SessionFactory() as session:
        await NeironychGenerationProviderService.sync_video(session, request_id=external_id, generation_id=gid)
        assert calls == [("get", external_id)]
    async with SessionFactory() as session:
        result = await NeironychGenerationProviderService.sync_video(
            session, request_id=external_id, generation_id=gid, allow_manual_review=True,
        )
        assert (result.status, result.provider, result.external_id) == ("generating", "neironych", external_id)
        assert calls == [("get", external_id), ("get", external_id)]

    state = "succeeded"
    for _ in range(2):
        async with SessionFactory() as session:
            result = await NeironychGenerationProviderService.sync_video(
                session, request_id=external_id, generation_id=gid, allow_manual_review=True,
            )
            assert result.status == "succeeded"
            assert result.result_url == "https://example.test/fixture.mp4"
    assert calls.count(("download", external_id)) == calls.count(("persist", None)) == 1

    async with SessionFactory() as session:
        await GenerationOutboxService.release(session, outbox_id, error="late terminal release")
        assert (await session.get(GenerationOutbox, outbox_id)).status == "completed"
        assert not (
            await session.scalars(
                select(WalletTransaction).where(WalletTransaction.reference_id == str(gid))
            )
        ).all()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model,age,status,parked",
    [
        ("seedance-2.5", 1780, "processing", False),
        ("seedance-2.5", 1810, "processing", True),
        ("seedance-2.5", 1780, "expired", True),
        ("kling-4.0", 1810, "processing", True),
        ("happywan", 7180, "processing", False),
        ("happywan", 7210, "processing", True),
    ],
)
async def test_accepted_video_absolute_processing_budget(
    monkeypatch, model, age, status, parked,
):
    from app.db.models import WalletTransaction
    from app.services.generation_reliability import MANUAL_REVIEW_STATUS, NEIRONYCH_MANUAL_REVIEW_KEY
    from app.services.neironych_generation_provider import NeironychGenerationProviderService

    user, _ = await _create_user_with_wallet("Provider deadline")
    now = datetime.now(timezone.utc)
    # Even an old configured 24h value cannot override a provider's processing window.
    monkeypatch.setattr(settings, "neironych_generation_reconcile_max_age_seconds", 86400)
    monkeypatch.setattr(settings, "neironych_poll_seconds", 0)
    async with SessionFactory() as session:
        g = Generation(
            user_id=user.id, kind="text_to_video", status="generating", prompt="synthetic",
            cost_rox=Decimal("3"), provider="neironych", external_id=str(uuid.uuid4()),
            parameters={"_model_id": model, "_provider_submitted_at": (now - timedelta(seconds=age)).isoformat(),
                        "_provider_route": ["neironych", "nexus"], "_provider_route_index": 0},
        )
        session.add(g)
        await session.flush()
        outbox = GenerationOutboxService.add(session, g.id)
        await session.flush()
        gid, external, oid = g.id, g.external_id, outbox.id
        await session.commit()

    calls = []

    class Client:
        def __init__(self, *_args):
            pass

        async def get_video(self, request_id):
            calls.append(request_id)
            return status, "timeout" if status == "expired" else "", {}

        async def aclose(self):
            pass

    monkeypatch.setattr("app.services.neironych_generation_provider.NeironychVideoClient", Client)
    for _ in range(2):
        async with SessionFactory() as session:
            await NeironychGenerationProviderService.sync_video(session, request_id=external, generation_id=gid)
    async with SessionFactory() as session:
        g = await session.get(Generation, gid)
        outbox = await session.get(GenerationOutbox, oid)
        assert bool(g.parameters.get(NEIRONYCH_MANUAL_REVIEW_KEY)) == parked
        assert (g.status, g.provider, g.external_id) == ("generating", "neironych", external)
        assert g.parameters["_provider_route_index"] == 0
        assert outbox.status == (MANUAL_REVIEW_STATUS if parked else "pending")
        assert not (await session.scalars(
            select(WalletTransaction).where(WalletTransaction.reference_id == str(gid))
        )).all()
    assert calls == [external] * (1 if parked else 2)



@pytest.mark.asyncio
async def test_final_due_read_delivers_done_once_even_with_concurrent_worker(monkeypatch):
    from app.db.models import WalletTransaction
    from app.services.media_assets import MediaAssetService
    from app.services.neironych_generation_provider import NeironychGenerationProviderService

    user, _ = await _create_user_with_wallet("Last due read")
    monkeypatch.setattr(settings, "neironych_generation_reconcile_max_age_seconds", 7200)
    monkeypatch.setattr(settings, "neironych_poll_seconds", 0)
    async with SessionFactory() as session:
        g = Generation(
            user_id=user.id, kind="text_to_video", status="generating", prompt="synthetic",
            cost_rox=Decimal("3"), provider="neironych", external_id=str(uuid.uuid4()),
            parameters={"_model_id": "seedance-2.5", "_provider_submitted_at": (
                datetime.now(timezone.utc) - timedelta(seconds=1810)
            ).isoformat()},
        )
        session.add(g)
        await session.flush()
        outbox = GenerationOutboxService.add(session, g.id)
        await session.flush()
        gid, external, oid = g.id, g.external_id, outbox.id
        await session.commit()

    calls = []

    class Client:
        def __init__(self, *_args):
            pass

        async def get_video(self, request_id):
            calls.append(("get", request_id))
            await asyncio.sleep(0.05)
            return "done", "", {}

        async def download_content_to(self, request_id, path, *, max_bytes):
            calls.append(("download", request_id))
            path.write_bytes(b"fixture video")
            return "video/mp4"

        async def aclose(self):
            pass

    async def persist_asset(*args, **kwargs):
        calls.append(("persist", None))
        return object()

    monkeypatch.setattr("app.services.neironych_generation_provider.NeironychVideoClient", Client)
    monkeypatch.setattr(MediaAssetService, "persist_ready_local_file", persist_asset)
    monkeypatch.setattr(MediaAssetService, "public_view", lambda asset: {"url": "https://example.test/fixture.mp4"})

    async def poll():
        async with SessionFactory() as session:
            await NeironychGenerationProviderService.sync_video(session, request_id=external, generation_id=gid)

    await asyncio.gather(poll(), poll())
    await poll()
    assert calls == [("get", external), ("download", external), ("persist", None)]
    async with SessionFactory() as session:
        g = await session.get(Generation, gid)
        outbox = await session.get(GenerationOutbox, oid)
        assert (g.status, g.external_id, g.result_url) == ("succeeded", external, "https://example.test/fixture.mp4")
        assert outbox.status == "completed"
        assert not (await session.scalars(
            select(WalletTransaction).where(WalletTransaction.reference_id == str(gid))
        )).all()



@pytest.mark.asyncio
async def test_generation_hard_timeout_does_not_overwrite_concurrent_terminal_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "generation_hard_timeout_seconds", 60)
    user, _ = await _create_user_with_wallet("HardTimeoutConcurrent")
    old_started = datetime.now(timezone.utc) - timedelta(minutes=5)
    old_created = datetime.now(timezone.utc) - timedelta(hours=1)

    async with SessionFactory() as session:
        generation = Generation(
            user_id=user.id,
            kind="text_to_video",
            status="generating",
            prompt="concurrently completed",
            cost_rox=Decimal("3"),
            provider="neironych",
            external_id="task_hard_concurrent",
            parameters={
                "_model_id": "seedance-2.5",
                "_provider_submitted_at": old_started.isoformat(),
            },
        )
        session.add(generation)
        await session.flush()
        generation.created_at = old_created
        await session.commit()
        generation_id = generation.id

    real_factory = SessionFactory
    factory_calls = 0

    class CompleteBeforeLock:
        def __init__(self) -> None:
            self.session_context = real_factory()

        async def __aenter__(self):
            async with real_factory() as completing_session:
                current = await completing_session.get(Generation, generation_id)
                assert current is not None
                current.status = "succeeded"
                current.error = None
                current.result_url = "https://cdn.example/result.mp4"
                await completing_session.commit()
            return await self.session_context.__aenter__()

        async def __aexit__(self, exc_type, exc, tb):
            return await self.session_context.__aexit__(exc_type, exc, tb)

    def racing_factory():
        nonlocal factory_calls
        factory_calls += 1
        if factory_calls == 2:
            return CompleteBeforeLock()
        return real_factory()

    monkeypatch.setattr(generation_worker_module, "SessionFactory", racing_factory)

    await GenerationWorkerService._expire_stuck_generations()

    async with real_factory() as session:
        completed = await session.get(Generation, generation_id)
        assert completed is not None
        assert completed.status == "succeeded"
        assert completed.error is None
        assert completed.result_url == "https://cdn.example/result.mp4"
        assert completed.parameters.get("_reconciliation_required") is not True


def test_retry_backoff_is_capped() -> None:
    assert retry_delay_seconds(1) == 2
    assert retry_delay_seconds(2) == 4
    assert retry_delay_seconds(20) == 256
