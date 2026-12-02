"""Verified web referrals must work without creating any Telegram identities."""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException, Request
from sqlalchemy import select, text

from app.api.v1 import web_auth
from app.core.config import settings
from app.db.models import Payment, ReferralRelation, ReferralReward, User, Wallet
from app.db.referral_models import ReferralEvent
from app.db.session import SessionFactory
from app.services.partner import PartnerService
from app.services.partner_promo_program import PartnerPromoProgramService
from app.services.referral_antifraud import ReferralAntifraudService
from app.services.referrals import ReferralService
from app.services.wallet import WalletService
from app.services.web_identity import verified_telegram_identity, verified_web_identity
from app.services.web_referrals import parse_web_referral, registration_referral, web_referral_code


async def register(session, provider="google", subject=None, **options):
    return await verified_web_identity(
        session, provider=provider, subject=subject or uuid4().hex,
        display_name="ROXY QA", display_email=None, **options,
    )


@pytest.mark.parametrize("provider", ["google", "yandex", "email"])
@pytest.mark.asyncio
async def test_web_only_inviter_and_visitor_get_first_relation_without_reward(monkeypatch, provider):
    monkeypatch.setattr(settings, "public_base_url", "https://studio.example")
    subject = uuid4().hex
    async with SessionFactory() as session:
        inviter = await register(session)
        initial = (await session.get(Wallet, inviter.id)).balance
        link = PartnerService.referral_web_link(None, public_id=inviter.id)
        assert link is not None
        code = parse_qs(urlsplit(link).query)["ref"][0]
        visitor = await register(session, provider, subject, referral_code=code)
        assert visitor.telegram_id is None and inviter.telegram_id is None
        assert (await session.get(ReferralRelation, visitor.id)).inviter_user_id == inviter.id
        events = (await session.scalars(
            select(ReferralEvent).where(ReferralEvent.visitor_user_id == visitor.id)
        )).all()
        assert len(events) == 1
        assert events[0].attached and events[0].visitor_telegram_id is None
        assert events[0].inviter_user_id == inviter.id and events[0].inviter_telegram_id is None
        assert (await session.get(Wallet, inviter.id)).balance == initial
        assert await session.scalar(
            select(ReferralReward).where(ReferralReward.partner_user_id == inviter.id)
        ) is None

        second = await register(session)
        assert (await register(session, provider, subject, referral_code=web_referral_code(second.id))).id == visitor.id
        assert (await session.get(ReferralRelation, visitor.id)).inviter_user_id == inviter.id
        existing_subject = uuid4().hex
        existing = await register(session, "google", existing_subject)
        assert (await register(session, "google", existing_subject, referral_code=code)).id == existing.id
        assert (await register(session, "yandex", link_user_id=existing.id, referral_code=code)).id == existing.id
        assert await session.get(ReferralRelation, existing.id) is None


@pytest.mark.asyncio
async def test_concurrent_first_sign_in_keeps_one_referral():
    async with SessionFactory() as session:
        code_a = web_referral_code((await register(session)).id)
        code_b = web_referral_code((await register(session)).id)
    subject = uuid4().hex

    async def concurrent_signup(code):
        async with SessionFactory() as session:
            return (await register(session, "google", subject, referral_code=code)).id

    left, right = await asyncio.gather(concurrent_signup(code_a), concurrent_signup(code_b))
    assert left == right
    async with SessionFactory() as session:
        assert (await session.get(ReferralRelation, left)).inviter_user_id in {
            parse_web_referral(code_a).public_id, parse_web_referral(code_b).public_id,
        }
        events = (await session.scalars(
            select(ReferralEvent).where(ReferralEvent.visitor_user_id == left)
        )).all()
        assert len(events) == 1 and events[0].attached


@pytest.mark.asyncio
async def test_legacy_web_referral_still_resolves_telegram_inviter():
    async with SessionFactory() as session:
        telegram_id = 900_000_000_000 + uuid4().int % 10_000_000_000
        inviter = User(telegram_id=telegram_id, first_name="Legacy", is_active=True)
        session.add(inviter)
        await session.commit()
        visitor = await register(session, referral_code=f"ref_{telegram_id}")
        assert visitor.telegram_id is None
        assert (await session.get(ReferralRelation, visitor.id)).inviter_user_id == inviter.id


@pytest.mark.asyncio
async def test_public_web_invite_can_also_use_optional_verified_telegram():
    async with SessionFactory() as session:
        inviter = await register(session)
        telegram_id = 900_000_000_000 + uuid4().int % 10_000_000_000
        visitor = await verified_telegram_identity(
            session, verified_user={"id": telegram_id, "first_name": "Web visitor"},
            referral_code=web_referral_code(inviter.id),
        )
        assert inviter.telegram_id is None
        assert visitor.telegram_id == telegram_id
        assert (await session.get(ReferralRelation, visitor.id)).inviter_user_id == inviter.id


@pytest.mark.asyncio
async def test_web_caps_do_not_disable_inviter_and_self_ref_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "referral_antifraud_burst_max", 2)
    monkeypatch.setattr(settings, "referral_antifraud_burst_autoban", True)
    monkeypatch.setattr(settings, "referral_antifraud_burst_window_seconds", 120)
    async with SessionFactory() as session:
        inviter = await register(session)
        self_result = await ReferralAntifraudService.attach_new_user(
            session, visitor=inviter, inviter_public_id=inviter.id, web_registration=True,
        )
        assert self_result.reason == "self_ref"
        code = web_referral_code(inviter.id)
        first = await register(session, referral_code=code)
        later = await register(session, referral_code=code)
        assert await session.get(ReferralRelation, first.id) is not None
        assert await session.get(ReferralRelation, later.id) is None
        assert (await session.get(User, inviter.id)).is_active


@pytest.mark.asyncio
async def test_web_referral_uses_existing_paid_event_and_amounts_once(monkeypatch):
    monkeypatch.setattr(PartnerPromoProgramService, "get_config", AsyncMock(return_value=SimpleNamespace(
        is_active=True, welcome_rox=Decimal("0"), first_line_percent=Decimal("30"),
        topup_partner_rox=Decimal("10"),
    )))
    async with SessionFactory() as session:
        inviter = await register(session)
        visitor = await register(session, referral_code=web_referral_code(inviter.id))
        payment = Payment(
            user_id=visitor.id, provider="fixture", amount=Decimal("500"), currency="RUB",
            rox_amount=Decimal("500"), status="paid", payload={},
        )
        session.add(payment)
        await session.flush()
        tx = await WalletService.credit(
            session, user_id=visitor.id, amount=Decimal("500"), kind="payment",
            reference_type="payment", reference_id=str(payment.id), idempotency_key=f"fixture:{payment.id}",
        )
        for _ in range(2):
            await ReferralService.accrue_from_payment(
                session, source_user_id=visitor.id, source_transaction_id=tx.id,
            )
        await session.commit()
        rewards = (await session.scalars(
            select(ReferralReward).where(ReferralReward.partner_user_id == inviter.id)
        )).all()
        assert len(rewards) == 1 and rewards[0].amount == Decimal("150.00")
        assert (await session.get(Wallet, inviter.id)).balance == Decimal("10.00")


def test_public_codes_are_bounded_and_conflicting_links_do_not_attribute():
    code = web_referral_code(uuid4())
    assert registration_referral(f"/mini-app/?ref={code}") == code
    assert registration_referral("/mini-app/?ref=777") == "ref_777"
    assert registration_referral(f"/mini-app/?ref={code}&startapp=ref_777") is None
    assert registration_referral(web_auth._target_path(f"/mini-app/?ref={code}&ref=ref_777")) is None
    assert parse_web_referral("ref_9223372036854775808") is None
    assert parse_web_referral("refw_invalid") is None
    assert registration_referral(web_auth._target_path(f"https://elsewhere.test/?ref={code}")) is None
    assert registration_referral(f"https://elsewhere.test/mini-app/?ref={code}") is None


@pytest.mark.asyncio
async def test_web_referral_audit_migration_is_backward_compatible_and_guards_downgrade():
    migration_path = Path(__file__).resolve().parents[1] / "alembic/versions/0050_web_referral_audit.py"
    migration = run_path(str(migration_path))

    def exercise(sync_session):
        connection = sync_session.connection()
        connection.execute(text(
            "CREATE TEMPORARY TABLE referral_events (visitor_telegram_id BIGINT NOT NULL) ON COMMIT DROP"
        ))
        with Operations.context(MigrationContext.configure(connection)):
            migration["upgrade"]()
            connection.execute(text("INSERT INTO pg_temp.referral_events VALUES (123), (NULL)"))
            with pytest.raises(RuntimeError, match="verified web referral audit records"):
                migration["downgrade"]()
            assert connection.execute(text(
                "SELECT COUNT(*) FROM pg_temp.referral_events"
            )).scalar_one() == 2
            connection.execute(text(
                "DELETE FROM pg_temp.referral_events WHERE visitor_telegram_id IS NULL"
            ))
            migration["downgrade"]()
            assert connection.execute(text(
                "SELECT attnotnull FROM pg_attribute "
                "WHERE attrelid = 'pg_temp.referral_events'::regclass "
                "AND attname = 'visitor_telegram_id'"
            )).scalar_one()

    async with SessionFactory.begin() as session:
        await session.run_sync(exercise)


@pytest.mark.asyncio
async def test_google_callback_accepts_referral_only_from_bound_consumed_state(monkeypatch):
    code = web_referral_code(uuid4())
    redis = AsyncMock()
    redis.getdel.return_value = json.dumps({
        "verifier": "verifier", "nonce": "nonce", "link_user_id": "",
        "next": f"/mini-app/?ref={code}",
    })
    exchange = AsyncMock(return_value=SimpleNamespace(
        subject="verified", display_name="ROXY QA", display_email=None,
    ))
    registrar = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(web_auth, "_google_canonical_host", lambda request: True)
    monkeypatch.setattr(web_auth, "_google_ready", lambda: True)
    monkeypatch.setattr(web_auth, "redis_from_request", lambda request: redis)
    monkeypatch.setattr(web_auth, "exchange_google_identity", exchange)
    monkeypatch.setattr(web_auth, "verified_web_identity", registrar)
    monkeypatch.setattr(web_auth, "issue_web_session", AsyncMock())
    request = Request({"type": "http", "headers": [(b"cookie", b"roxy_google_state=good")]})
    with pytest.raises(HTTPException) as forged:
        await web_auth.google_callback(request, AsyncMock(), state="wrong", code="fixture", error="")
    assert forged.value.status_code == 401
    exchange.assert_not_awaited()
    registrar.assert_not_awaited()
    response = await web_auth.google_callback(request, AsyncMock(), state="good", code="fixture", error="")
    assert response.status_code == 303
    assert response.headers["location"] == f"/mini-app/?ref={code}"
    redis.getdel.assert_awaited_once_with("roxy:google:state:good")
    assert registrar.await_args.kwargs["referral_code"] == code
