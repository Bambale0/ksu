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
