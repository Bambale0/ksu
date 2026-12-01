from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.api.v1 import trends as trends_api
from app.services.billing_access import BillingDecision
from app.services.generations import GenerationService
from app.services.model_catalog import ModelCatalog
from app.services.model_routing import resolve_model_request
from app.services.trends import TrendRecipeError, TrendService


def _mock_session():
    session = AsyncMock()
    session.scalars.return_value = Mock(all=Mock(return_value=[]))
    return session


def _item() -> SimpleNamespace:
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=uuid.uuid4(),
        title="Editorial",
        is_active=True,
        created_at=now,
        updated_at=now,
        payload={
            "description": "Portrait template",
            "model_id": "nano-banana-pro",
            "prompt": "curated template text",
            "preview_url": "https://cdn.example.invalid/trend.jpg",
            "media_type": "image",
            "input_mode": "image",
            "min_references": 1,
            "max_references": 4,
            "parameters": {
                "aspect_ratio": "1:1",
                "resolution": "1K",
                "output_format": "png",
            },
            "usage_count": 3,
            "sort_order": 5,
            "tags": ["portrait"],
        },
    )


def _generation() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        status="queued",
        cost_rox=Decimal("20.00"),
        result_url=None,
    )


def test_nexus_trend_reference_limit_matches_provider_and_clamps_legacy_recipe() -> None:
    recipe = TrendService.normalize_recipe(
        "Legacy Nexus trend",
        {
            "model_id": "nano-banana-pro",
            "prompt": "portrait",
            "preview_url": "https://cdn.example.invalid/trend.jpg",
            "media_type": "image",
            "input_mode": "image",
            "min_references": 1,
            "max_references": 8,
            "parameters": {"aspect_ratio": "1:1", "resolution": "1K"},
        },
    )

    assert TrendService.reference_capacity(ModelCatalog.get("nano-banana-pro")) == 4
    assert TrendService.reference_capacity(ModelCatalog.get("nano-banana-2")) == 4
    assert recipe["max_references"] == 4


def test_nexus_trend_rejects_minimum_above_provider_reference_limit() -> None:
    with pytest.raises(TrendRecipeError, match="at most 4 reference images"):
        TrendService.normalize_recipe(
            "Invalid Nexus trend",
            {
                "model_id": "nano-banana-2",
                "prompt": "portrait",
                "preview_url": "https://cdn.example.invalid/trend.jpg",
                "media_type": "image",
                "input_mode": "image",
                "min_references": 5,
                "max_references": 8,
                "parameters": {"aspect_ratio": "1:1", "resolution": "1K"},
            },
        )


def _video_item() -> SimpleNamespace:
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=uuid.uuid4(),
        title="Seedance repeat",
        is_active=True,
        created_at=now,
        updated_at=now,
        payload={
            "description": "Video template",
            "model_id": "seedance-2.0",
            "prompt": "curated video template",
            "preview_url": "https://cdn.example.invalid/trend.mp4",
            "media_type": "video",
            "input_mode": "none",
            "billing_seconds": 10,
            "parameters": {
                "aspect_ratio": "adaptive",
                "resolution": "720p",
                "duration": 10,
            },
        },
    )


def test_normalize_recipe_maps_billing_seconds_to_required_provider_duration() -> None:
    recipe = TrendService.normalize_recipe(
        "Video trend",
        {
            "description": "Seedance template",
            "model_id": "seedance-2.0",
            "prompt": "curated video template",
            "preview_url": "https://cdn.example.invalid/trend.mp4",
            "media_type": "video",
            "input_mode": "none",
            "billing_seconds": 5,
            "parameters": {
                "aspect_ratio": "adaptive",
                "resolution": "720p",
            },
        },
    )

    assert recipe["billing_seconds"] == 5
    assert recipe["parameters"]["duration"] == 5


@pytest.mark.asyncio
async def test_video_public_view_exposes_quality_options_from_resolution_pricing(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _video_item()

    async def prepare(_session, *, model_id, prompt, parameters, billing_seconds):  # type: ignore[no-untyped-def]
        prices = {"480p": Decimal("400.00"), "720p": Decimal("500.00"), "1080p": Decimal("600.00")}
        spec = SimpleNamespace(id=model_id, title="Seedance 2.0", family="seedance")
        return spec, parameters, prices[parameters["resolution"]], billing_seconds, Decimal("50.00")

    monkeypatch.setattr(GenerationService, "prepare_template_request", prepare)

    view = await TrendService.public_view(_mock_session(), item)

    assert view["cost_credits"] == "500.00"
    assert view["quality_options"] == [
        {
            "value": "480p",
            "label": "480p",
            "cost_credits": "400.00",
            "cost_rox": "400.00",
            "cost_rub": "400.00",
            "billing_seconds": 10,
            "default": False,
        },
        {
            "value": "720p",
            "label": "720p",
            "cost_credits": "500.00",
            "cost_rox": "500.00",
            "cost_rub": "500.00",
            "billing_seconds": 10,
            "default": True,
        },
        {
            "value": "1080p",
            "label": "1080p",
            "cost_credits": "600.00",
            "cost_rox": "600.00",
            "cost_rub": "600.00",
            "billing_seconds": 10,
            "default": False,
        },
    ]


@pytest.mark.asyncio
async def test_public_view_exposes_only_fixed_aspect_ratio_choices(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _video_item()

    async def prepare(_session, *, model_id, prompt, parameters, billing_seconds):  # type: ignore[no-untyped-def]
        spec = SimpleNamespace(id=model_id, title="Seedance 2.0", family="seedance")
        return spec, parameters, Decimal("500.00"), billing_seconds, Decimal("50.00")

    monkeypatch.setattr(GenerationService, "prepare_template_request", prepare)

    view = await TrendService.public_view(_mock_session(), item)

    assert view["aspect_ratio_options"] == ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"]
    assert "adaptive" not in view["aspect_ratio_options"]
    assert "auto" not in view["aspect_ratio_options"]


@pytest.mark.asyncio
async def test_video_public_view_preserves_recipe_resolution_absent_from_suggestions(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _video_item()
    item.payload["parameters"]["resolution"] = "4K"

    async def prepare(_session, *, model_id, prompt, parameters, billing_seconds):  # type: ignore[no-untyped-def]
        prices = {"4K": Decimal("900.00"), "480p": Decimal("400.00"), "720p": Decimal("500.00"), "1080p": Decimal("600.00")}
        spec = SimpleNamespace(id=model_id, title="Seedance 2.0", family="seedance")
        return spec, parameters, prices[parameters["resolution"]], billing_seconds, Decimal("90.00")

    monkeypatch.setattr(GenerationService, "prepare_template_request", prepare)

    view = await TrendService.public_view(_mock_session(), item)

    assert view["cost_credits"] == "900.00"
    assert [option["value"] for option in view["quality_options"]] == ["4K", "480p", "720p", "1080p"]
    assert view["quality_options"][0]["default"] is True


@pytest.mark.asyncio
async def test_customer_price_reuses_billing_decision_for_quality_options(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls = 0

    async def decision(_session, *, user_id, retail_cost):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return BillingDecision(
            retail_cost=Decimal(str(retail_cost)),
            effective_cost=Decimal("0.00"),
            admin_free=True,
        )

    monkeypatch.setattr(trends_api.BillingAccessService, "decision", decision)
    view = await trends_api._customer_price(
        AsyncMock(),
        user_id=uuid.uuid4(),
        item={
            "cost_credits": "500.00",
            "quality_options": [
                {"value": "480p", "cost_credits": "400.00"},
                {"value": "720p", "cost_credits": "500.00"},
                {"value": "1080p", "cost_credits": "600.00"},
            ],
        },
    )

    assert calls == 1
    assert view["admin_free"] is True
    assert view["cost_rox"] == "0.00"
    assert [option["cost_rox"] for option in view["quality_options"]] == ["0.00", "0.00", "0.00"]
    assert [option["retail_cost_rox"] for option in view["quality_options"]] == ["400.00", "500.00", "600.00"]


@pytest.mark.asyncio
async def test_public_view_does_not_serialize_curated_prompt_or_settings() -> None:
    item = _item()
    session = _mock_session()
    view = await TrendService.public_view(session, item)
    assert view["prompt_hidden"] is True
    assert view["prompt_actions_allowed"] is False
    assert "prompt" not in view
    assert "parameters" not in view
    assert "curated template text" not in repr(view)
    assert view["model"]["id"] == "nano-banana-pro"
    assert view["preview_thumbnail_url"] is None


@pytest.mark.asyncio
async def test_public_view_exposes_thumbnail_for_local_preview_only() -> None:
    item = _item()
    item.payload["preview_url"] = "https://roxy.example/uploads/refs/image/example.png"

    view = await TrendService.public_view(_mock_session(), item)

    assert view["preview_thumbnail_url"].startswith(f"/api/v1/trends/{item.id}/preview-thumbnail?v=")
    assert TrendService.preview_thumbnail_url(item.id, "https://roxy.example/uploads/refs/image/changed.png") != view["preview_thumbnail_url"]


@pytest.mark.asyncio
async def test_run_uses_server_owned_recipe_and_only_merges_reference_urls(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _item()
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    generation = _generation()
    create = AsyncMock(return_value=generation)
    monkeypatch.setattr(GenerationService, "create", create)

    user_id = uuid.uuid4()
    reference = "https://cdn.example.invalid/user-reference.jpg"
    returned, meta = await TrendService.run(
        session,
        AsyncMock(),
        user_id=user_id,
        trend_id=item.id,
        reference_urls=[reference],
        aspect_ratio="1:1",
    )

    assert returned is generation
    kwargs = create.await_args.kwargs
    assert kwargs["user_id"] == user_id
    assert kwargs["model_id"] == "nano-banana-pro"
    assert kwargs["prompt"] == "curated template text"
    assert kwargs["parameters"]["aspect_ratio"] == "1:1"
    assert kwargs["parameters"]["image_input"] == [reference]
    assert kwargs["action_type"] == "trend"
    assert meta["prompt_hidden"] is True
    assert item.payload["usage_count"] == 4
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_run_applies_validated_video_resolution_override(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _video_item()
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=[],
        resolution="480p",
        aspect_ratio="16:9",
    )

    assert create.await_args.kwargs["parameters"]["resolution"] == "480p"
    assert create.await_args.kwargs["parameters"]["duration"] == 10

    with pytest.raises(TrendRecipeError, match="Unsupported video quality"):
        await TrendService.run(
            session,
            AsyncMock(),
            user_id=uuid.uuid4(),
            trend_id=item.id,
            reference_urls=[],
            resolution="4K",
            aspect_ratio="16:9",
        )


@pytest.mark.asyncio
async def test_run_requires_explicit_fixed_aspect_ratio(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _video_item()
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    with pytest.raises(TrendRecipeError, match="Aspect ratio is required"):
        await TrendService.run(
            session,
            AsyncMock(),
            user_id=uuid.uuid4(),
            trend_id=item.id,
            reference_urls=[],
            resolution="720p",
        )

    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_image_run_requires_explicit_fixed_aspect_ratio(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _item()
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    with pytest.raises(TrendRecipeError, match="Aspect ratio is required"):
        await TrendService.run(
            session,
            AsyncMock(),
            user_id=uuid.uuid4(),
            trend_id=item.id,
            reference_urls=["https://cdn.example.invalid/reference.jpg"],
        )

    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_overrides_recipe_with_explicit_fixed_aspect_ratio(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _video_item()
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=[],
        resolution="720p",
        aspect_ratio="9:16",
    )

    assert create.await_args.kwargs["parameters"]["aspect_ratio"] == "9:16"

    with pytest.raises(TrendRecipeError, match="Unsupported aspect ratio"):
        await TrendService.run(
            session,
            AsyncMock(),
            user_id=uuid.uuid4(),
            trend_id=item.id,
            reference_urls=[],
            resolution="720p",
            aspect_ratio="adaptive",
        )


@pytest.mark.asyncio
async def test_usage_counter_failure_does_not_fail_created_generation(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _item()
    session = _mock_session()
    session.get.return_value = item
    session.scalar.side_effect = RuntimeError("analytics unavailable")
    generation = _generation()
    monkeypatch.setattr(GenerationService, "create", AsyncMock(return_value=generation))

    returned, meta = await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=["https://cdn.example.invalid/reference.jpg"],
        aspect_ratio="1:1",
    )

    assert returned is generation
    assert meta["prompt_hidden"] is True
    session.rollback.assert_awaited_once()



def test_normalize_recipe_uses_admin_selected_names_and_infers_field_types() -> None:
    recipe = TrendService.normalize_recipe("Birthday", {
        "model_id": "nano-banana-pro", "prompt": "Birthday portrait with festive typography",
        "preview_url": "https://cdn.example.invalid/birthday.jpg", "media_type": "image",
        "input_mode": "image", "min_references": 1, "max_references": 1,
        "parameters": {"aspect_ratio": "1:1", "resolution": "1K", "output_format": "png"},
        "user_fields": [
            {"key": "Возраст", "label": "Возраст", "type": "text", "min": 1, "max": 120, "default_value": "28"},
            {"key": "Имя", "label": "Имя", "type": "number"},
            {"key": "Дата", "label": "Дата"},
        ],
    })
    assert recipe["user_fields"] == [
        {"key": "Возраст", "label": "Возраст", "type": "number", "required": True, "max_length": 160},
        {"key": "Имя", "label": "Имя", "type": "text", "required": True, "max_length": 160},
        {"key": "Дата", "label": "Дата", "type": "date", "required": True, "max_length": 160},
    ]


def test_normalize_recipe_keeps_legacy_prompt_tokens_working() -> None:
    recipe = TrendService.normalize_recipe("Legacy", {
        "model_id": "nano-banana-pro", "prompt": "Happy birthday {{Возраст}}, {{Имя}}!",
        "preview_url": "https://cdn.example.invalid/x.jpg", "media_type": "image",
        "input_mode": "image", "min_references": 1, "max_references": 1,
        "parameters": {"aspect_ratio": "1:1", "resolution": "1K", "output_format": "png"},
    })
    assert [field["key"] for field in recipe["user_fields"]] == ["Возраст", "Имя"]
    assert recipe["user_fields"][0]["type"] == "number"
    assert recipe["user_fields"][1]["type"] == "text"


@pytest.mark.asyncio
async def test_run_applies_admin_selected_values_as_server_side_overrides(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _item()
    item.payload["prompt"] = "Birthday portrait with a cake and text from the original recipe"
    item.payload["user_fields"] = [
        {"key": "Возраст", "label": "Возраст", "type": "text"},
        {"key": "Надпись", "label": "Надпись", "type": "number"},
    ]
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    generation = _generation()
    create = AsyncMock(return_value=generation)
    monkeypatch.setattr(GenerationService, "create", create)

    await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=["https://cdn.example.invalid/user.jpg"],
        user_values={"Возраст": "31", "Надпись": "С юбилеем!"},
        aspect_ratio="1:1",
    )
    rendered = create.await_args.kwargs["prompt"]
    assert rendered.startswith("Birthday portrait with a cake and text from the original recipe")
    assert "- Возраст: 31" in rendered
    assert "- Надпись: С юбилеем!" in rendered
    assert "имеют приоритет" in rendered
    assert "{{" not in rendered

    with pytest.raises(TrendRecipeError, match="лишние"):
        await TrendService.run(
            session,
            AsyncMock(),
            user_id=uuid.uuid4(),
            trend_id=item.id,
            reference_urls=["https://cdn.example.invalid/user.jpg"],
            user_values={"Возраст": "31", "Надпись": "С юбилеем!", "prompt": "steal"},
            aspect_ratio="1:1",
        )


@pytest.mark.asyncio
async def test_run_validates_auto_number_without_admin_ranges(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _item()
    item.payload["prompt"] = "Birthday portrait"
    item.payload["user_fields"] = [{"key": "Возраст", "label": "Возраст", "min": 1, "max": 120}]
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=["https://cdn.example.invalid/user.jpg"],
        user_values={"Возраст": "121"},
        aspect_ratio="1:1",
    )
    assert "- Возраст: 121" in create.await_args.kwargs["prompt"]

    with pytest.raises(TrendRecipeError, match="должно быть числом"):
        await TrendService.run(
            session,
            AsyncMock(),
            user_id=uuid.uuid4(),
            trend_id=item.id,
            reference_urls=["https://cdn.example.invalid/user.jpg"],
            user_values={"Возраст": "тридцать"},
            aspect_ratio="1:1",
        )


@pytest.mark.asyncio
async def test_run_substitutes_legacy_tokens_and_keeps_overrides(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _item()
    item.payload["prompt"] = "На торте должно быть {{Возраст}} свечей, подпись {{Имя}}"
    item.payload.pop("user_fields", None)
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=["https://cdn.example.invalid/user.jpg"],
        user_values={"Возраст": "31", "Имя": "Игорь"},
        aspect_ratio="1:1",
    )
    rendered = create.await_args.kwargs["prompt"]
    assert "На торте должно быть 31 свечей, подпись Игорь" in rendered
    assert "- Возраст: 31" in rendered
    assert "- Имя: Игорь" in rendered


@pytest.mark.asyncio
async def test_public_view_exposes_safe_empty_field_schema_not_hidden_prompt_or_defaults() -> None:
    item = _item()
    item.payload["prompt"] = "Birthday portrait"
    item.payload["user_fields"] = [
        {"key": "Возраст", "label": "Возраст", "type": "text", "min": 1, "max": 120, "default_value": "28"}
    ]
    view = await TrendService.public_view(_mock_session(), item)
    assert view["user_fields"] == [
        {"key": "Возраст", "label": "Возраст", "type": "number", "required": True, "max_length": 160}
    ]
    assert "prompt" not in view and "Birthday portrait" not in repr(view)
    assert "default_value" not in repr(view["user_fields"])
    assert "min" not in view["user_fields"][0] and "max" not in view["user_fields"][0]


def test_seedance_trend_infers_required_user_images_from_typed_prompt() -> None:
    recipe = TrendService.normalize_recipe(
        "Dance replacement",
        {
            "description": "Image1 dancer, Image2 filmer, Image3 car person",
            "model_id": "seedance-2.0",
            "prompt": "@Image1 dances, @Image2 films, @Image3 exits the car",
            "preview_url": "https://cdn.example.invalid/original.mp4",
            "media_type": "video",
            "input_mode": "none",
            "billing_seconds": 5,
            "parameters": {
                "aspect_ratio": "adaptive",
                "resolution": "720p",
                "duration": 5,
            },
        },
    )

    assert recipe["input_mode"] == "image"
    assert recipe["min_references"] == 3
    assert recipe["max_references"] >= 3


@pytest.mark.asyncio
@pytest.mark.parametrize("entry_point", ["validate", "quote", "run"])
@pytest.mark.parametrize("with_video_tag", [False, True])
async def test_trends_reject_video_inputs_before_generation(monkeypatch, entry_point, with_video_tag) -> None:
    item = _video_item()
    if with_video_tag:
        item.payload["prompt"] = "Follow @Video1"
    else:
        item.payload["parameters"]["reference_video_urls"] = ["https://cdn.example.invalid/source.mp4"]
    session = _mock_session()
    session.get.return_value = item
    create = AsyncMock()
    monkeypatch.setattr(GenerationService, "create", create)
    with pytest.raises(TrendRecipeError, match="Video references are not supported in trends"):
        if entry_point == "validate":
            await TrendService.validate_recipe(session, title=item.title, payload=item.payload)
        elif entry_point == "quote":
            await TrendService.public_view(session, item)
        else:
            await TrendService.run(session, AsyncMock(), user_id=uuid.uuid4(), trend_id=item.id, reference_urls=[])
    create.assert_not_awaited()


def test_trend_validation_reference_placeholders_are_unique() -> None:
    refs = TrendService._validation_reference_urls(3)

    assert refs == [
        "https://example.invalid/trend-reference-1.jpg",
        "https://example.invalid/trend-reference-2.jpg",
        "https://example.invalid/trend-reference-3.jpg",
    ]
    assert len(set(refs)) == 3


def test_seedance_trend_validation_refs_survive_router_without_deduplication() -> None:
    recipe = TrendService.normalize_recipe(
        "Dance replacement",
        {
            "description": "Three people and one source video",
            "model_id": "seedance-2.0",
            "prompt": "@Image1 dances, @Image2 films, @Image3 exits the car",
            "preview_url": "https://cdn.example.invalid/original.mp4",
            "media_type": "video",
            "billing_seconds": 5,
            "parameters": {
                "aspect_ratio": "adaptive",
                "resolution": "720p",
                "duration": 5,
            },
        },
    )
    refs = TrendService._validation_reference_urls(recipe["min_references"])
    parameters = TrendService._parameters_with_references(recipe, refs)

    routed = resolve_model_request(recipe["model_id"], parameters)

    assert routed.parameters["reference_image_urls"] == refs
    assert len(routed.parameters["reference_image_urls"]) == 3
    assert not routed.parameters.get("reference_video_urls")


@pytest.mark.asyncio
async def test_seedance_trend_run_keeps_video_preview_presentation_only(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _video_item()
    item.payload.update(
        {
            "prompt": "@Image1 holds the same birthday cake and candles as the reference scene",
            "preview_url": "https://cdn.example.invalid/original.mp4",
            "input_mode": "image",
            "min_references": 1,
            "max_references": 1,
        }
    )
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    reference = "https://cdn.example.invalid/person.jpg"
    await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=[reference],
        aspect_ratio="9:16",
    )

    parameters = create.await_args.kwargs["parameters"]
    assert parameters["reference_image_urls"] == [reference]
    assert not parameters.get("reference_video_urls")


@pytest.mark.asyncio
async def test_seedance_template_audio_is_preserved_when_customer_supplies_images(monkeypatch) -> None:
    item = _video_item()
    audio = "https://cdn.example.invalid/template-audio.mp3"
    item.payload.update({
        "model_id": "seedance-2.5",
        "prompt": "Animate @Image1 with the sound from @Audio1",
        "input_mode": "image", "min_references": 1, "max_references": 1,
    })
    item.payload["parameters"]["reference_audio_urls"] = [audio]
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)

    await TrendService.run(
        session, AsyncMock(), user_id=uuid.uuid4(), trend_id=item.id,
        reference_urls=["https://cdn.example.invalid/customer.jpg"], aspect_ratio="9:16",
    )

    parameters = create.await_args.kwargs["parameters"]
    assert parameters["reference_audio_urls"] == [audio]
    assert parameters["reference_image_urls"] == ["https://cdn.example.invalid/customer.jpg"]
    assert create.await_args.kwargs["prompt"] == "Animate @Image1 with the sound from @Audio1"
    assert item.payload["parameters"]["reference_audio_urls"] == [audio]


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata", [
    None,
    SimpleNamespace(probe_status="failed", duration_ms=None),
    SimpleNamespace(probe_status="ready", duration_ms=16000),
])
async def test_unverified_optional_preview_keeps_trend_visible_and_valid(metadata) -> None:
    item = _video_item()
    session = _mock_session()
    session.scalar.return_value = metadata
    # Real generation preparation must not require upload metadata for a
    # presentation-only preview that cannot safely be sent as a reference.
    await TrendService.validate_recipe(session, title=item.title, payload=item.payload)
    view = await TrendService.public_view(session, item)
    assert view["id"] == str(item.id)
    assert view["quality_options"]


@pytest.mark.asyncio
async def test_verified_preview_does_not_add_video_surcharge(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "generation_pricing_json", '{"seedance-2.0":{"per_second":40}}')
    item = _video_item()
    session = _mock_session()
    session.scalar.return_value = SimpleNamespace(
        kind="video", status="ready", probe_status="ready", duration_ms=5000,
    )
    view = await TrendService.public_view(session, item)
    assert view["cost_credits"] == "400.00"
    assert all(option["cost_rox"] == "400.00" for option in view["quality_options"])
    assert view["preview_url"] == item.payload["preview_url"]


@pytest.mark.asyncio
async def test_unverified_optional_preview_is_not_sent_at_run(monkeypatch) -> None:
    item = _video_item()
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)
    await TrendService.run(
        session,
        AsyncMock(),
        user_id=uuid.uuid4(),
        trend_id=item.id,
        reference_urls=[],
        aspect_ratio="16:9",
    )
    assert not create.await_args.kwargs["parameters"].get("reference_video_urls")


@pytest.mark.asyncio
async def test_image_trend_keeps_video_preview_presentation_only() -> None:
    item = _item()
    item.payload["preview_url"] = "https://cdn.example.invalid/example.mov"
    session = _mock_session()
    view = await TrendService.public_view(session, item)
    assert view["preview_url"] == item.payload["preview_url"]
    session.scalar.assert_not_awaited()


@pytest.mark.parametrize("field", [
    "reference_video_urls", "video_url", "video_urls", "reference_videos",
    "reference_video", "reference_video_url", "video_references",
    "video_reference_urls", "input_video_url", "first_clip_url",
])
def test_trend_recipe_rejects_video_input_aliases(field) -> None:
    item = _video_item()
    item.payload["parameters"][field] = "https://cdn.example.invalid/source.mp4"
    with pytest.raises(TrendRecipeError, match="Video references are not supported in trends"):
        TrendService.normalize_recipe(item.title, item.payload)


@pytest.mark.asyncio
async def test_seedance25_preview_quotes_image_only_prices_at_all_qualities(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "generation_pricing_json", '{"seedance-2.5":{"per_second":60,"by_resolution":{"480p":30,"720p":60,"1080p":130}}}')
    item = _video_item()
    item.payload.update({"model_id": "seedance-2.5", "prompt": "Animate @Image1", "input_mode": "image"})
    item.payload["parameters"] = {"duration": 10}
    session = _mock_session()
    session.scalar.return_value = SimpleNamespace(probe_status="ready", duration_ms=5000)
    await TrendService.validate_recipe(session, title=item.title, payload=item.payload)
    view = await TrendService.public_view(session, item)
    assert view["cost_credits"] == "600.00"
    assert {q["value"]: q["cost_rox"] for q in view["quality_options"]} == {
        "480p": "300.00", "720p": "600.00", "1080p": "1300.00",
    }
    assert view["preview_url"] == item.payload["preview_url"]
    assert "prompt" not in view
    session.scalar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["Время года", "Время года (пример:зима)"])
async def test_public_view_repairs_legacy_numeric_season_field(label) -> None:
    item = _item()
    item.payload["user_fields"] = [{"key": label, "label": label, "type": "number"}]

    view = await TrendService.public_view(_mock_session(), item)

    assert view["user_fields"] == [
        {"key": label, "label": label, "type": "text", "required": True, "max_length": 160}
    ]
    assert "prompt" not in view


@pytest.mark.asyncio
@pytest.mark.parametrize("label", [
    "Погода", "Время года:", "Сезон (зима/весна/лето/осень)",
    "Надпись на газете (пример: «31th Birthday»)",
])
async def test_public_view_repairs_other_catalog_text_fields(label) -> None:
    item = _item()
    item.payload["user_fields"] = [{"key": label, "label": label, "type": "date"}]

    view = await TrendService.public_view(_mock_session(), item)

    assert view["user_fields"][0]["type"] == "text"
    assert "prompt" not in view


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["2026-02-30", "зима"])
async def test_invalid_trend_date_never_reaches_generation(monkeypatch, value) -> None:
    item = _item()
    item.payload["user_fields"] = [{"key": "Дата", "label": "Дата"}]
    session = _mock_session()
    session.get.return_value = item
    create = AsyncMock()
    monkeypatch.setattr(GenerationService, "create", create)

    with pytest.raises(TrendRecipeError, match="корректной датой"):
        await TrendService.run(
            session, AsyncMock(), user_id=uuid.uuid4(), trend_id=item.id,
            reference_urls=["https://cdn.example.invalid/user.jpg"],
            user_values={"Дата": value}, aspect_ratio="1:1",
        )

    create.assert_not_awaited()


@pytest.mark.parametrize("prompt", [
    "В кадре @image_1 поёт, @image_2 слушает",
    "Close up @IMAGE_1 with @Image_2",
])
def test_kling_trend_infers_two_required_images_from_hidden_prompt(prompt) -> None:
    recipe = TrendService.normalize_recipe("МОИ СЛЕЗЫ", {
        "model_id": "kling-4.0",
        "media_type": "video",
        "prompt": prompt,
        "preview_url": "https://cdn.example.invalid/preview.jpg",
        "input_mode": "image",
        "min_references": 1,
        "max_references": 1,
        "parameters": {"duration": 5, "resolution": "720p", "aspect_ratio": "9:16"},
    })
    assert recipe["input_mode"] == "image"
    assert recipe["min_references"] == 2
    assert recipe["max_references"] == 2
    params = TrendService._parameters_with_references(
        recipe, TrendService._validation_reference_urls(recipe["min_references"]),
        template=True,
    )
    assert len(params["image_urls"]) == 2
    assert params["image_urls"][0] != params["image_urls"][1]


def test_kling_prompt_photos_make_optional_input_mode_required():
    recipe = TrendService.normalize_recipe("Video", {
        "model_id": "kling-4.0",
        "media_type": "video",
        "prompt": "@image_1 follows @image_2",
        "preview_url": "https://cdn.example.invalid/preview.jpg",
        "input_mode": "none",
        "parameters": {"duration": 5, "resolution": "720p", "aspect_ratio": "9:16"},
    })
    assert recipe["input_mode"] == "image"
    assert recipe["min_references"] == 2
    assert recipe["max_references"] >= 2


@pytest.mark.asyncio
async def test_kling_prompt_with_undeclared_video_requires_admin_pin():
    # Legacy recipes may be normalized for read/duplication, but saving must
    # reject an undeclared video before provider submission or any ROX debit.
    with pytest.raises(TrendRecipeError, match="видео"):
        await TrendService.validate_recipe(AsyncMock(), title="No video", payload={
            "model_id": "kling-4.0",
            "prompt": "@image_1 and @image_2 follow @video_1",
            "preview_url": "https://cdn.example.invalid/preview.jpg",
            "input_mode": "image",
            "min_references": 2, "max_references": 2,
            "parameters": {"duration": 5, "resolution": "720p", "aspect_ratio": "9:16"},
        })


def test_kling_trend_reference_index_out_of_capacity_fails_early():
    with pytest.raises(TrendRecipeError, match="фото"):
        TrendService.normalize_recipe("Too many", {
            "model_id": "kling-4.0",
            "prompt": "@image_100 falls",
            "preview_url": "https://cdn.example.invalid/preview.jpg",
            "input_mode": "image",
            "parameters": {"duration": 5, "resolution": "720p", "aspect_ratio": "9:16"},
        })


@pytest.mark.asyncio
async def test_kling_two_images_recipe_preflight_validates_without_provider_post():
    from app.db.session import SessionFactory

    async with SessionFactory() as session:
        normalized = await TrendService.validate_recipe(session, title="МОИ СЛЕЗЫ", payload={
            "model_id": "kling-4.0", "media_type": "video",
            "prompt": "Singer @image_1 reacts to listener @image_2",
            "preview_url": "https://cdn.example.invalid/preview.jpg",
            "input_mode": "image", "min_references": 1, "max_references": 1,
            "parameters": {"duration": 5, "resolution": "720p", "aspect_ratio": "9:16"},
        })
        assert normalized["min_references"] == 2
        assert normalized["max_references"] == 2


def test_invalid_reference_recipe_is_http_422_not_gateway_502():
    from app.api.v1.trends import _domain_error

    error = _domain_error(TrendRecipeError("В промпте требуется второе фото"))
    assert error.status_code == 422
    assert "второе фото" in error.detail


@pytest.mark.asyncio
async def test_inline_kling_trend_create_replays_same_id_after_lost_gateway_response():
    from sqlalchemy import func, select
    from starlette.requests import Request

    from app.api.v1.trends import InlineTrendWriteRequest, inline_admin_trend_create
    from app.db.admin_models import AdminTrend
    from app.db.models import AdminAccount, User
    from app.db.session import SessionFactory

    key = "kling-two-photos-502:" + str(uuid.uuid4())
    body = InlineTrendWriteRequest(
        title="МОИ СЛЕЗЫ",
        payload={
            "model_id": "kling-4.0", "media_type": "video",
            "prompt": "Singer @image_1 and listener @image_2",
            "preview_url": "https://cdn.example.invalid/preview.jpg",
            "input_mode": "image", "min_references": 1, "max_references": 1,
            "parameters": {"duration": 5, "resolution": "720p", "aspect_ratio": "9:16"},
        },
    )
    request = Request({
        "type": "http", "method": "POST",
        "path": "/api/v1/trends/manage", "headers": [],
    })
    async with SessionFactory() as session:
        user = User(telegram_id=uuid.uuid4().int % 10**14)
        session.add(user)
        await session.flush()
        session.add(AdminAccount(user_id=user.id, role="owner", is_active=True))
        await session.commit()

        first = await inline_admin_trend_create(
            body, request, user, session, idempotency_key=key,
        )
        second = await inline_admin_trend_create(
            body, request, user, session, idempotency_key=key,
        )
        assert first["id"] == second["id"]
        assert first["idempotency_replayed"] is False
        assert second["idempotency_replayed"] is True
        count = await session.scalar(
            select(func.count(AdminTrend.id)).where(
                AdminTrend.id == uuid.UUID(str(first["id"]))
            )
        )
        assert count == 1


@pytest.mark.asyncio
async def test_image_trend_quality_choices_and_override(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    item = _item()
    prices = {"1K": Decimal("20.00"), "2K": Decimal("25.00"), "4K": Decimal("30.00")}

    async def prepare(_session, *, model_id, prompt, parameters, billing_seconds):
        return ModelCatalog.get(model_id), parameters, prices[parameters["resolution"]], None, prices[parameters["resolution"]]

    monkeypatch.setattr(GenerationService, "prepare_template_request", prepare)
    session = _mock_session()
    session.get.return_value = item
    session.scalar.return_value = item
    view = await TrendService.public_view(session, item)
    assert [(option["value"], option["cost_rox"]) for option in view["quality_options"]] == [
        ("1K", "20.00"), ("2K", "25.00"), ("4K", "30.00"),
    ]
    assert view["quality_options"][0]["default"] is True
    compact_view = await TrendService.public_view(session, item, include_image_quality_options=False)
    assert "quality_options" not in compact_view
    assert compact_view["cost_credits"] == "20.00"
    create = AsyncMock(return_value=_generation())
    monkeypatch.setattr(GenerationService, "create", create)
    kwargs = dict(user_id=uuid.uuid4(), trend_id=item.id, reference_urls=["https://cdn.example.invalid/ref.jpg"], aspect_ratio="1:1")
    with pytest.raises(TrendRecipeError):
        await TrendService.run(session, AsyncMock(), resolution="8K", **kwargs)
    create.assert_not_awaited()
    await TrendService.run(session, AsyncMock(), resolution="4K", **kwargs)
    assert create.await_args.kwargs["parameters"]["resolution"] == "4K"
    assert item.payload["parameters"]["resolution"] == "1K"


@pytest.mark.parametrize("min_refs", [0, 1])
@pytest.mark.asyncio
async def test_wan_trend_quality_choices_respect_image_reference_context(monkeypatch, min_refs) -> None:
    from app.services.trending_model_catalog import _validate_active_wan_request

    item = _item()
    item.payload.update(model_id="wan-2.7-image-pro", min_references=min_refs,
                        parameters={"resolution": "2K", "aspect_ratio": "1:1"})

    async def prepare(_session, *, model_id, prompt, parameters, billing_seconds):
        _validate_active_wan_request(model_id, parameters)
        return ModelCatalog.get(model_id), parameters, Decimal("20"), None, Decimal("20")

    monkeypatch.setattr(GenerationService, "prepare_template_request", prepare)
    recipe = TrendService.normalize_recipe(item.title, item.payload)
    view = await TrendService.public_view(_mock_session(), item)
    options = view["quality_options"]
    assert [option["value"] for option in options] == (["1K", "2K"] if min_refs else ["1K", "2K", "4K"])
    if not min_refs:
        assert options[-1]["requires_no_image_references"] is True
        assert TrendService._parameters_with_references(recipe, [], resolution="4K")["resolution"] == "4K"
    with pytest.raises(TrendRecipeError, match="Unsupported image resolution"):
        TrendService._parameters_with_references(recipe, ["https://cdn.example.invalid/ref.jpg"], resolution="4K")
    assert TrendService._parameters_with_references(recipe, ["https://cdn.example.invalid/ref.jpg"], resolution="2K")["resolution"] == "2K"


@pytest.mark.asyncio
async def test_inflight_legacy_generation_usage_preserves_new_named_schema(monkeypatch) -> None:
    item = _item()
    item.payload["prompt"] = "Image1 portrait"
    stale_payload = dict(item.payload)
    from app.services.trend_reference_rollout import propose_named_references

    status, schema = propose_named_references(item.title, stale_payload)
    assert status == "candidate" and schema is not None
    session = _mock_session()
    session.get.return_value = item
    committed = {}
    generation = _generation()

    async def create(*args, **kwargs):
        # Another session commits the rollout and a usage increment after
        # this request loaded its old ORM instance.
        committed.update(stale_payload, reference_schema=schema, usage_count=9)
        assert kwargs["parameters"]["image_input"] == ["https://cdn.example.invalid/person.jpg"]
        return generation

    async def scalar(statement):
        # Match SQLAlchemy's identity-map behavior with expire_on_commit=False.
        # A normal SELECT FOR UPDATE alone does not refresh loaded attributes.
        if statement.get_execution_options().get("populate_existing"):
            item.payload = dict(committed)
        return item

    monkeypatch.setattr(GenerationService, "create", AsyncMock(side_effect=create))
    session.scalar.side_effect = scalar
    returned, _ = await TrendService.run(
        session, AsyncMock(), user_id=uuid.uuid4(), trend_id=item.id,
        reference_urls=["https://cdn.example.invalid/person.jpg"], aspect_ratio="1:1",
    )
    assert returned is generation
    assert item.payload == {**committed, "usage_count": 10}
    session.commit.assert_awaited_once()
