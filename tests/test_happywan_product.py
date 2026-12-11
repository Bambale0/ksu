from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.config import settings
from app.services import happywan_product as product
from app.services.generations import GenerationService
from app.services.model_catalog import ModelCatalog
from app.services.model_ui_contract import build_public_model_ui_schema

VIDEO = "https://example.com/ref.mp4"
RATES = {"happywan": {"per_second": 7, "by_resolution": {"480p": 4, "720p": 7, "1080p": 15}}}


@pytest.fixture
def enabled(monkeypatch):
    import json
    monkeypatch.setattr(settings, "happywan_enabled", True)
    monkeypatch.setattr(settings, "neironych_api_key", "test-only")
    monkeypatch.setattr(settings, "generation_pricing_json", json.dumps(RATES))


@pytest.mark.parametrize(
    ("environment", "override", "key", "expected"),
    [
        ("production", None, "test-placeholder", True),
        ("production", False, "test-placeholder", False),
        ("production", None, "", False),
        ("development", None, "test-placeholder", False),
        ("development", True, "test-placeholder", True),
    ],
)
def test_happywan_rollout_defaults_only_to_production(
    monkeypatch, enabled, environment, override, key, expected,
):
    monkeypatch.setattr(settings, "app_env", environment)
    monkeypatch.setattr(settings, "happywan_enabled", override)
    monkeypatch.setattr(settings, "neironych_api_key", key)
    assert product.available() is expected
    assert ("happywan" in {model["id"] for model in ModelCatalog.list()}) is expected


def test_catalog_is_gated_and_has_all_resolution_prices(monkeypatch, enabled):
    assert "happywan" in {m["id"] for m in ModelCatalog.list()}
    schema = build_public_model_ui_schema(ModelCatalog.get("happywan").public_dict())
    fields = {f["name"]: f for f in schema["fields"]}
    assert fields["reference_image_urls"]["max_items"] == 50
    assert fields["reference_video_urls"]["max_items"] == 10
    assert fields["reference_audio_urls"]["max_items"] == 10
    monkeypatch.setattr(settings, "generation_pricing_json", "{}")
    assert "happywan" not in {m["id"] for m in ModelCatalog.list()}
    assert not product.available()


@pytest.mark.asyncio
async def test_quote_ignores_client_duration_and_counts_duplicate_video_slots(enabled):
    session = SimpleNamespace(info={"current_user_id": uuid4()},
        scalar=AsyncMock(return_value=SimpleNamespace(duration_ms=8250, probe_status="ready", kind="video", video_codec="h264")))
    spec, clean, cost, seconds, rate = await GenerationService.prepare_request(
        session, model_id="happywan", prompt="Video1 and Video2",
        parameters={"duration": 5, "reference_video_urls": [VIDEO, VIDEO]},
        billing_seconds=1,
    )
    assert spec.id == "happywan"
    assert clean["reference_video_urls"] == [VIDEO, VIDEO]
    assert cost == Decimal("150.50")
    assert rate == Decimal("7")
    assert seconds == 22
    assert session.scalar.await_count == 1


@pytest.mark.asyncio
async def test_edit_inherits_source_length_and_ignores_fake_billing_seconds(enabled):
    session = SimpleNamespace(info={"current_user_id": uuid4()},
        scalar=AsyncMock(return_value=SimpleNamespace(duration_ms=8250, probe_status="ready", kind="video", video_codec="h264")))
    _, clean, cost, _, _ = await GenerationService.prepare_request(
        session, model_id="happywan", prompt="Edit Video1",
        parameters={"scenario": "edit", "reference_video_urls": [VIDEO]},
        billing_seconds=1,
    )
    assert "duration" not in clean and "aspect_ratio" not in clean
    assert cost == Decimal("115.50")


@pytest.mark.asyncio
async def test_unverified_video_rejected_before_billing(enabled):
    session = SimpleNamespace(info={"current_user_id": uuid4()}, scalar=AsyncMock(return_value=None))
    with pytest.raises(ValueError, match="видео"):
        await GenerationService.prepare_request(session, model_id="happywan", prompt="Video1",
            parameters={"reference_video_urls": [VIDEO]})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("duration_ms", "count", "expected_error"),
    [(1999, 1, "каждого"), (45001, 1, "каждого"), (22501, 2, "Общая")],
)
async def test_video_reference_duration_limits_checked_before_quote(enabled, duration_ms, count, expected_error):
    reference = SimpleNamespace(duration_ms=duration_ms, probe_status="ready", kind="video", video_codec="h264")
    session = SimpleNamespace(info={"current_user_id": uuid4()}, scalar=AsyncMock(return_value=reference))
    with pytest.raises(ValueError, match=expected_error):
        await GenerationService.prepare_request(
            session, model_id="happywan", prompt="Golden reference",
            parameters={"duration": 5, "reference_video_urls": [VIDEO] * count},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(("duration_ms", "count", "expected"), [(2000, 1, "49.00"), (22500, 2, "350.00")])
async def test_video_reference_duration_boundaries_are_inclusive(enabled, duration_ms, count, expected):
    reference = SimpleNamespace(duration_ms=duration_ms, probe_status="ready", kind="video", video_codec="h264")
    session = SimpleNamespace(info={"current_user_id": uuid4()}, scalar=AsyncMock(return_value=reference))
    _, _, cost, _, _ = await GenerationService.prepare_request(
        session, model_id="happywan", prompt="Golden reference",
        parameters={"duration": 5, "reference_video_urls": [VIDEO] * count},
    )
    assert cost == Decimal(expected)


def test_happywan_trend_declares_video_and_photo_slots():
    from app.services.trends import TrendService
    recipe = TrendService.normalize_recipe("Test", {
        "model_id": "happywan", "preview_url": "https://example.com/preview.mp4",
        "prompt": "Image2 follows @Video 1", "parameters": {"duration": 5},
    })
    assert recipe["min_references"] == 2
    assert recipe["video_reference_count"] == 1


@pytest.mark.asyncio
async def test_happywan_template_estimate_never_reads_fake_video_metadata(enabled):
    session = SimpleNamespace(info={}, scalar=AsyncMock(side_effect=AssertionError("fake media lookup")))
    _, _, cost, seconds, _ = await GenerationService.prepare_template_request(
        session, model_id="happywan", prompt="Video1",
        parameters={"duration": 5, "reference_video_urls": ["https://example.invalid/future.mp4"]},
        future_reference_fields=("reference_video_urls",),
    )
    assert cost == Decimal("35.00") and seconds == 5
    with pytest.raises(ValueError, match="видео"):
        await GenerationService.prepare_request(session, model_id="happywan", prompt="Video1",
            parameters={"duration": 5, "reference_video_urls": ["https://example.invalid/future.mp4"]})


@pytest.mark.asyncio
async def test_happywan_edit_template_price_is_unknown_until_upload(enabled):
    session = SimpleNamespace(info={})
    _, _, cost, seconds, _ = await GenerationService.prepare_template_request(
        session, model_id="happywan", prompt="Video1",
        parameters={"scenario": "edit", "reference_video_urls": ["https://example.invalid/future.mp4"]},
        future_reference_fields=("reference_video_urls",),
    )
    assert cost == Decimal("0") and seconds is None


@pytest.mark.asyncio
async def test_happywan_owner_quote_debit_and_idempotent_refund(enabled):
    from sqlalchemy import select
    from app.db.models import User, Wallet
    from app.db.reference_models import UserReference
    from app.db.reliability_models import GenerationOutbox
    from app.db.session import SessionFactory
    from app.services.generation_provider import GenerationProviderService
    from app.services.wallet import WalletService

    class TestRedis:
        async def eval(self, *_args, **_kwargs):
            return [1, 60]

    async with SessionFactory() as session:
        owner = User(telegram_id=10**12 + uuid4().int % 10**12, first_name="HappyWan test")
        stranger = User(telegram_id=2*10**12 + uuid4().int % 10**12, first_name="Other test")
        session.add_all([owner, stranger])
        await session.flush()
        for user in (owner, stranger):
            await WalletService.ensure_wallet(session, user.id)
            await WalletService.credit(session, user_id=user.id, amount=Decimal("200"),
                kind="test_credit", idempotency_key=f"happywan-test:{user.id}")
        url = f"https://example.invalid/{uuid4()}.mp4"
        session.add(UserReference(user_id=owner.id, kind="video", status="ready",
            source_url=url, duration_ms=8250, video_codec="h264", probe_status="ready"))
        await session.commit()
        params = {"duration": 5, "reference_video_urls": [url]}
        with pytest.raises(ValueError, match="видео"):
            await GenerationService.create(session, TestRedis(), user_id=stranger.id,
                model_id="happywan", prompt="Video1", parameters=params, wake=False)
        with pytest.raises(ValueError, match="Quote is no longer valid"):
            await GenerationService.create(session, TestRedis(), user_id=owner.id,
                model_id="happywan", prompt="Video1", parameters=params,
                expected_cost_rox=Decimal("1"), wake=False)
        generation = await GenerationService.create(session, TestRedis(), user_id=owner.id,
            model_id="happywan", prompt="Video1", parameters=params,
            expected_cost_rox=Decimal("92.75"), wake=False)
        assert generation.provider == "neironych"
        assert generation.parameters["_provider_route"] == ["neironych"]
        assert generation.cost_rox == Decimal("92.75")
        wallet = await session.get(Wallet, owner.id)
        assert wallet.balance == Decimal("107.25")
        outbox = await session.scalar(select(GenerationOutbox).where(
            GenerationOutbox.generation_id == generation.id))
        assert outbox.status == "pending"
        await GenerationProviderService.fail_and_refund(session, generation.id, "test failure")
        await GenerationProviderService.fail_and_refund(session, generation.id, "duplicate failure")
        await session.refresh(wallet)
        await session.refresh(outbox)
        assert wallet.balance == Decimal("200.00")
        assert outbox.status == "failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("resolution,rate", [("480p", 10), ("720p", 25), ("1080p", 45)])
async def test_approved_happywan_retail_rates(monkeypatch, enabled, resolution, rate):
    from app.core.config import DEFAULT_GENERATION_PRICING_JSON, _generation_pricing_with_defaults
    from app.services.admin_pricing import _activate_runtime_tariff, validate_tariff_payload

    monkeypatch.setattr(settings, "generation_pricing_json", _generation_pricing_with_defaults("{}"))
    assert product.retail_rates()[resolution] == Decimal(rate)
    import json
    tariff = json.loads(DEFAULT_GENERATION_PRICING_JSON)["happywan"]
    assert tariff["per_second"] == 25
    validate_tariff_payload({"generation_pricing": {"happywan": tariff}})
    session = SimpleNamespace(info={"current_user_id": uuid4()},
        scalar=AsyncMock(return_value=SimpleNamespace(duration_ms=8250, probe_status="ready", kind="video", video_codec="h264")))
    _, _, cost, _, unit = await GenerationService.prepare_request(
        session, model_id="happywan", prompt="Video1",
        parameters={"duration": 5, "resolution": resolution, "reference_video_urls": [VIDEO]},
    )
    assert unit == Decimal(rate)
    assert cost == (Decimal("13.25") * rate).quantize(Decimal("0.01"))
    # Published admin tariff takes precedence over defaults.
    monkeypatch.setattr(settings, "music_generation_price_rox", settings.music_generation_price_rox)
    _activate_runtime_tariff({"generation_pricing": {"happywan": {
        "per_second": 26, "by_resolution": {"480p": 11, "720p": 26, "1080p": 46}}}})
    assert product.retail_rates()[resolution] == Decimal(rate + 1)
