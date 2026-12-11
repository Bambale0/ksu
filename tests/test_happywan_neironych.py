from __future__ import annotations

import json

import httpx
import pytest

from app.providers.neironych_video import NeironychVideoClient

from app.services.neironych_video_contracts import normalize_neironych_video_input

PHOTO = "https://media.example/photo.jpg"
VIDEO = "https://media.example/source.mp4"
AUDIO = "https://media.example/track.mp3"


def recipe(**changes):
    return {
        "prompt": "Animate Image10 with @Video 1 and Audio1. FileImage1 stays literal.",
        "image_urls": [f"{PHOTO}?slot={i}" for i in range(1, 11)],
        "video_urls": [VIDEO],
        "audio_urls": [AUDIO],
        "duration": 45,
        "resolution": "1080P",
        "aspect_ratio": "9:16",
        "generate_audio": False,
        **changes,
    }


def test_mixed_reference_wire_contract():
    result = normalize_neironych_video_input("happywan", recipe())
    assert result == {
        "prompt": "Animate @Image 10 with @Video 1 and @Audio 1. FileImage1 stays literal.",
        "reference_images": [{"url": f"{PHOTO}?slot={i}"} for i in range(1, 11)],
        "reference_videos": [{"url": VIDEO}],
        "reference_audios": [{"url": AUDIO}],
        "duration": 45,
        "resolution": "1080p",
        "aspect_ratio": "9:16",
        "generate_audio": False,
        "n": 1,
    }


def test_edit_omits_output_duration_and_geometry():
    result = normalize_neironych_video_input("happywan", {
        "prompt": "Recolor @Video 1",
        "scenario": "edit",
        "video_urls": [VIDEO],
    })
    assert result["omni_reference_task_type"] == "edit"
    assert result["reference_videos"] == [{"url": VIDEO}]
    assert "duration" not in result
    assert "aspect_ratio" not in result


@pytest.mark.parametrize("changes", [
    {"duration": 46}, {"duration": -1}, {"duration": True}, {"generate_audio": 0},
    {"scenario": "extend"}, {"start_image": PHOTO}, {"end_image": PHOTO}, {"seed": 0},
    {"prompt": "Animate Image11"}, {"video_urls": ["http://media.example/source.mp4"]},
    {"image_urls": [PHOTO] * 51}, {"video_urls": [VIDEO] * 11},
    {"audio_urls": [AUDIO] * 11}, {"omni_reference_task_type": "auto"},
])
def test_rejects_unsupported_or_out_of_range_input(changes):
    with pytest.raises(ValueError):
        normalize_neironych_video_input("happywan", recipe(**changes))



def test_text_duration_minimum_and_audio_only():
    plain = normalize_neironych_video_input("happywan", {"prompt": "A bird in fog", "duration": 2})
    assert plain["duration"] == 2
    assert plain["resolution"] == "720p"
    assert plain["aspect_ratio"] == "adaptive"
    assert "reference_images" not in plain
    audio = normalize_neironych_video_input("happywan", {"prompt": "Follow Audio1", "audio_urls": [AUDIO]})
    assert audio["reference_audios"] == [{"url": AUDIO}]


def test_maximum_references_preserve_slot_order_and_multiplicity():
    request = {
        "prompt": "Use Image50 with Video10 and Audio10",
        "image_urls": [PHOTO] * 50,
        "video_urls": [VIDEO] * 10,
        "audio_urls": [AUDIO] * 10,
    }
    result = normalize_neironych_video_input("happywan", request)
    assert result["prompt"] == "Use @Image 50 with @Video 10 and @Audio 10"
    assert len(result["reference_images"]) == 50
    assert len(result["reference_videos"]) == 10
    assert len(result["reference_audios"]) == 10
    assert request["prompt"] == "Use Image50 with Video10 and Audio10"



@pytest.mark.asyncio
async def test_native_video_client_submits_and_checks_the_same_happywan_task():
    calls = []

    async def gateway(request):
        calls.append((request.method, request.url.path))
        if request.method == "POST":
            assert request.headers["Idempotency-Key"] == "generation:happywan:1"
            body = json.loads(request.content)
            assert body["model"] == "happywan"
            assert body["prompt"] == "Animate @Image 10 with @Video 1 and @Audio 1. FileImage1 stays literal."
            assert body["reference_videos"] == [{"url": VIDEO}]
            return httpx.Response(202, json={"request_id": "hw-1"})
        return httpx.Response(200, json={
            "request_id": "hw-1", "status": "done",
            "usage": {"billed_seconds": "46.25"},
        })

    async with httpx.AsyncClient(
        base_url="https://neironych.test", transport=httpx.MockTransport(gateway),
    ) as transport:
        client = NeironychVideoClient("fixture", "https://neironych.test", client=transport)
        task_id = await client.create_video(
            model="happywan", payload=recipe(), idempotency_key="generation:happywan:1",
        )
        status, _, reply = await client.get_video(task_id)

    assert status == "done"
    assert reply["usage"]["billed_seconds"] == "46.25"
    assert calls == [("POST", "/v1/videos/generations"), ("GET", "/v1/videos/hw-1")]


@pytest.mark.asyncio
async def test_roxy_worker_freezes_canonical_happywan_references_without_reordering(monkeypatch):
    import uuid
    from decimal import Decimal
    from unittest.mock import AsyncMock

    from app.core.config import settings
    from app.db.models import Generation
    from app.providers.neironych_submission import SNAPSHOT_KEY, saved_body
    from app.services.neironych_generation_provider import NeironychGenerationProviderService

    local_photo = "/synthetic/photo.jpg"
    monkeypatch.setattr(
        NeironychGenerationProviderService, "_public_reference_url",
        staticmethod(lambda url: PHOTO if url == local_photo else url),
    )
    gen = Generation(
        id=uuid.uuid4(), user_id=uuid.uuid4(), kind="multimodal_video",
        prompt="Image2 follows Video1 with Audio1", cost_rox=Decimal("1"),
        provider="neironych", status="queued",
        parameters={
            "_model_id": "happywan",
            "_provider_route": ["neironych"],
            "_provider_route_index": 0,
            "prompt": "Image2 follows Video1 with Audio1",
            "reference_image_urls": [local_photo, local_photo],
            "reference_video_urls": [VIDEO],
            "reference_audio_urls": [AUDIO],
            "duration": 5,
            "resolution": "720p",
            "aspect_ratio": "9:16",
            "generate_audio": False,
        },
    )
    service = NeironychGenerationProviderService
    assert service.handles(gen)
    assert "happywan" in service.VIDEO_MODEL_IDS
    session = AsyncMock()
    await service._freeze_new_submission(session, gen)
    snapshot = gen.parameters[SNAPSHOT_KEY]
    key = f"generation:{gen.id}:provider:0"
    body = saved_body(snapshot, model="happywan", key=key, base_url=settings.neironych_api_base_url)
    wire = json.loads(body)
    assert snapshot["endpoint"] == "/v1/videos/generations"
    assert wire["reference_images"] == [{"url": PHOTO}, {"url": PHOTO}]
    assert wire["reference_videos"] == [{"url": VIDEO}]
    assert wire["reference_audios"] == [{"url": AUDIO}]
    assert wire["prompt"] == "@Image 2 follows @Video 1 with @Audio 1"
    assert wire["generate_audio"] is False
    assert gen.parameters["reference_image_urls"] == [local_photo, local_photo]
    gen.parameters = {**gen.parameters, "prompt": "new prompt"}
    await service._freeze_new_submission(session, gen)
    assert gen.parameters[SNAPSHOT_KEY]["body_json"] == body


def test_product_recipe_rejects_ambiguous_reference_aliases_and_preserves_input():
    from app.services.happywan_contract import prepare_happywan_product_recipe

    source = {"prompt": "Image2", "reference_image_urls": [PHOTO, PHOTO]}
    prepared = prepare_happywan_product_recipe(source, resolve_url=lambda url: url)
    assert prepared["image_urls"] == [PHOTO, PHOTO]
    assert source["reference_image_urls"] == [PHOTO, PHOTO]
    with pytest.raises(ValueError):
        prepare_happywan_product_recipe(
            {**source, "image_urls": [PHOTO]}, resolve_url=lambda url: url
        )
    with pytest.raises(ValueError):
        prepare_happywan_product_recipe(
            {"prompt": "a", "reference_video_urls": [None]}, resolve_url=lambda url: url
        )


def test_happywan_route_is_neironych_only():
    from app.services.generation_provider_routing import route_for_model, route_options

    assert route_for_model("happywan") == ("neironych",)
    assert route_options()["happywan"] == [["neironych"]]


def test_happywan_additive_billing_uses_measured_milliseconds():
    from decimal import Decimal

    from app.services.happywan_contract import calculate_happywan_charge

    seconds, cost = calculate_happywan_charge(
        output_duration_ms=5000, reference_video_durations_ms=[8000, 250],
        unit_price_rox=Decimal("3.50"),
    )
    assert seconds == Decimal("13.25")
    assert cost == Decimal("46.38")


@pytest.mark.parametrize("duration, refs, price", [
    (0, [], "1"), (True, [], "1"), (5000, [0], "1"),
    (5000, [None], "1"), (5000, [True], "1"),
    (5000, [1000] * 11, "1"), (5000, [], "NaN"),
    (5000, [], "Infinity"), (5000, [], "0"), (5000, [], "-1"),
])
def test_happywan_billing_rejects_untrusted_or_invalid_values(duration, refs, price):
    from decimal import Decimal

    from app.services.happywan_contract import calculate_happywan_charge

    with pytest.raises(ValueError):
        calculate_happywan_charge(
            output_duration_ms=duration, reference_video_durations_ms=refs,
            unit_price_rox=Decimal(price),
        )
