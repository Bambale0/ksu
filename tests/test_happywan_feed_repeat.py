from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.bot.handlers.feed import feed_remix
from app.core.config import settings
from app.services.feed import FeedError, FeedService
from app.services.feed_remix import FeedRemixService
from app.services.generations import GenerationService
from app.services.users import UserService


def test_happywan_repeat_counts_ordered_slots_not_distinct_urls() -> None:
    private_url = "/uploads/refs/image/private.png"
    source = SimpleNamespace(
        input_url=None,
        parameters={"_model_id": "happywan", "scenario": "reference",
                    "reference_image_urls": [private_url, private_url], "duration": 5},
        prompt="@Image 2",
    )
    assert FeedRemixService._reference_requirements(source, "happywan") == {
        "image_count": 2, "video_count": 0, "audio_count": 0, "required": True,
    }
    assert private_url not in repr(FeedRemixService._reusable_parameters(source, "happywan"))


@pytest.mark.asyncio
async def test_legacy_happywan_repeat_cannot_launch_with_author_media(monkeypatch) -> None:
    source = SimpleNamespace(parameters={"_model_id": "happywan"})
    monkeypatch.setattr(FeedService, "assert_surface_visible", AsyncMock(return_value=source))
    create = AsyncMock()
    monkeypatch.setattr(GenerationService, "create", create)
    with pytest.raises(FeedError):
        await FeedService.remix(None, None, source_generation_id=uuid4(), remix_author_id=uuid4(), surface="feed")
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_telegram_happywan_repeat_opens_composer_without_launch(monkeypatch) -> None:
    source_id = uuid4()
    source = SimpleNamespace(parameters={"_model_id": "happywan"}, source_feed_gen_id=None)
    monkeypatch.setattr(FeedService, "assert_surface_visible", AsyncMock(return_value=source))
    monkeypatch.setattr(UserService, "get_or_create", AsyncMock(return_value=SimpleNamespace(id=uuid4())))
    monkeypatch.setattr(settings, "public_base_url", "https://example.test")
    launch = AsyncMock()
    monkeypatch.setattr(FeedService, "remix", launch)
    answer = AsyncMock()
    call = SimpleNamespace(
        data=f"fd:r:g:r:0:{source_id}",
        from_user=SimpleNamespace(id=1),
        message=SimpleNamespace(answer=answer, chat=SimpleNamespace(type="private")),
        answer=AsyncMock(),
    )
    await feed_remix(call, None, None)
    launch.assert_not_awaited()
    markup = answer.await_args.kwargs["reply_markup"]
    button = markup.inline_keyboard[0][0]
    assert button.web_app.url == f"https://example.test/mini-app/remix/?source={source_id}&surface=feed"
