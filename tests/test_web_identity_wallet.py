"""Verified providers resolve to one wallet, never silently merge accounts."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.db.models import Wallet
from app.db.session import SessionFactory
from app.services.partner_promo_program import PartnerPromoProgramService
from app.services.wallet import WalletService
from app.services.web_identity import verified_telegram_identity, verified_web_identity


@pytest.mark.asyncio
async def test_verified_email_and_telegram_reuse_one_canonical_wallet():
    email = f"{uuid4().hex}@example.test"
    telegram = {"id": 900_000_000_000 + uuid4().int % 10_000_000_000, "first_name": "QA"}
    async with SessionFactory() as session:
        user = await verified_web_identity(
            session, provider="email", subject=email, display_name="QA", display_email=email,
        )
        owner = user.id
        assert user.telegram_id is None
        grant = (await PartnerPromoProgramService.get_config(session)).welcome_rox
        initial = await session.get(Wallet, owner)
        assert initial is not None and initial.balance == grant
        await WalletService.credit(
            session, user_id=owner, amount=Decimal("40"), kind="test_credit",
            reference_type="test", reference_id=str(owner), idempotency_key=f"web-test:{owner}",
        )
        await session.commit()
        linked = await verified_telegram_identity(session, verified_user=telegram, link_user_id=owner)
        assert linked.id == owner
        assert (await verified_telegram_identity(session, verified_user=telegram)).id == owner
        assert (await verified_web_identity(
            session, provider="email", subject=email, display_name="QA", display_email=email,
        )).id == owner
        wallet = await session.get(Wallet, owner)
        assert wallet is not None and wallet.balance == grant + Decimal("40.00")


@pytest.mark.asyncio
async def test_identity_collision_does_not_merge_two_wallets():
    emails = [f"{uuid4().hex}@example.test" for _ in range(2)]
    async with SessionFactory() as session:
        users = [
            await verified_web_identity(
                session, provider="email", subject=email, display_name="QA", display_email=email,
            )
            for email in emails
        ]
        assert users[0].id != users[1].id
        grant = (await PartnerPromoProgramService.get_config(session)).welcome_rox
        with pytest.raises(HTTPException) as conflict:
            await verified_web_identity(
                session, provider="email", subject=emails[0], display_name="QA",
                display_email=emails[0], link_user_id=users[1].id,
            )
        assert conflict.value.status_code == 409
        assert (await session.get(Wallet, users[0].id)).balance == grant
        assert (await session.get(Wallet, users[1].id)).balance == grant


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["email", "yandex", "google"])
async def test_web_registration_grants_configured_welcome_once(monkeypatch, provider):
    monkeypatch.setattr(
        PartnerPromoProgramService, "get_config",
        AsyncMock(return_value=SimpleNamespace(welcome_rox=Decimal("17"))),
    )
    subject = f"{uuid4().hex}@example.test" if provider == "email" else str(uuid4().int)
    telegram = {"id": 900_000_000_000 + uuid4().int % 10_000_000_000, "first_name": "QA"}
    async with SessionFactory() as session:
        user = await verified_web_identity(
            session, provider=provider, subject=subject, display_name="QA", display_email=None,
        )
        owner = user.id
        assert (await session.get(Wallet, owner)).balance == Decimal("17.00")
        repeated = await verified_web_identity(
            session, provider=provider, subject=subject, display_name="QA", display_email=None,
        )
        assert repeated.id == owner
        linked = await verified_telegram_identity(session, verified_user=telegram, link_user_id=owner)
        assert linked.id == owner
        assert (await verified_telegram_identity(session, verified_user=telegram)).id == owner
        assert (await session.get(Wallet, owner)).balance == Decimal("17.00")
