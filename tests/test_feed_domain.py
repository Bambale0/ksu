from __future__ import annotations

import hashlib
import random
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.db.feed_models import FeedComment
from app.db.history_models import GenerationHistoryState
from app.db.media_models import MediaAsset
from app.db.models import Generation, User
from app.db.session import SessionFactory
from app.db.social_models import GenerationLike
from app.services.feed import (
    FeedDerivativePublicationError,
    FeedMediaUnavailableError,
    FeedNotFoundError,
    FeedService,
)
from app.services.feed_static import FeedStaticStorage, FeedStaticStorageError
from app.services.local_media_storage import LOCAL_MEDIA_BUCKET, LocalMediaStorage


def _telegram_id() -> int:
    return random.randint(8_000_000_000_000, 8_999_999_999_999)


async def _user(session, name: str = "Feed") -> User:  # type: ignore[no-untyped-def]
    user = User(telegram_id=_telegram_id(), first_name=name)
    session.add(user)
    await session.flush()
    return user


async def _pending_generation(
    session,
    user: User,
    *,
    kind: str = "text_to_image",
    suffix: str = ".png",
    source_feed_gen_id=None,
    adult: bool = False,
    prompt: str = "secret source prompt",
) -> Generation:  # type: ignore[no-untyped-def]
    generation = Generation(
        user_id=user.id,
        kind=kind,
        status="succeeded",
        prompt=prompt,
        result_url=f"https://example.invalid/{random.randint(1, 999999999)}{suffix}",
        input_url="https://example.invalid/private-reference.png",
        cost_rox=Decimal("1.00"),
        provider="kie",
        parameters={
            "_model_id": "nano-banana-2",
            "image_url": "https://example.invalid/private-reference.png",
        },
        source_feed_gen_id=source_feed_gen_id,
        parent_generation_id=source_feed_gen_id,
        action_type="remix" if source_feed_gen_id else None,
        is_adult_content=adult,
    )
    session.add(generation)
    await session.commit()
    return generation


def _fixture_media_bytes(suffix: str) -> bytes:
    if suffix.lower() in {".mp4", ".mov"}:
        return (Path(__file__).parent / "fixtures" / "feed-playback.mp4").read_bytes()
    if suffix.lower() == ".webm":
        return b"\x1aE\xdf\xa3roxy-feed-fixture"
    if suffix.lower() in {".jpg", ".jpeg"}:
        return b"\xff\xd8\xffroxy-feed-fixture"
    if suffix.lower() == ".webp":
        return b"RIFF\x10\x00\x00\x00WEBProxy-feed-fixture"
    return b"\x89PNG\r\n\x1a\nroxy-feed-fixture"


async def _ready_generation(
    session,
    user: User,
    *,
    kind: str = "text_to_image",
    suffix: str = ".png",
    content_type: str = "image/png",
    source_feed_gen_id=None,
    adult: bool = False,
    prompt: str = "secret source prompt",
) -> Generation:  # type: ignore[no-untyped-def]
    generation = await _pending_generation(
        session,
        user,
        kind=kind,
        suffix=suffix,
        source_feed_gen_id=source_feed_gen_id,
        adult=adult,
        prompt=prompt,
    )
    provider_url = generation.result_url
    extension = ".mp4" if suffix.lower() in {".mp4", ".mov"} else suffix.lower()
    filename = f"test-{generation.id}{extension}"
    path = FeedStaticStorage.ensure_root() / filename
    path.write_bytes(_fixture_media_bytes(extension))
    local_url = f"{FeedStaticStorage.public_prefix()}/{filename}"
    params = dict(generation.parameters or {})
    params["_provider_result_urls"] = [provider_url]
    params["_result_urls"] = [local_url]
    params["_feed_static"] = True
    generation.parameters = params
    generation.result_url = local_url
    session.add(
        MediaAsset(
            generation_id=generation.id,
            user_id=user.id,
            ordinal=0,
            source_url=provider_url,
            status="ready",
            bucket="test-feed",
            object_key=f"feed/{generation.id}{suffix}",
            content_type=content_type,
            size_bytes=1024,
        )
    )
    await session.commit()
    return generation


@pytest.mark.asyncio
async def test_completed_image_generation_publishes_to_feed() -> None:
    async with SessionFactory() as session:
        author = await _user(session, "Image")
        generation = await _ready_generation(session, author)
        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
            prompt_visible=True,
            references_visible=True,
        )
        await session.commit()

        rows = await FeedService.get_feed_generations(session, sort="recent")
        assert generation.id in {row.id for row in rows}
        card = await FeedService.get_feed_generation_card(
            session,
            generation_id=generation.id,
            viewer_user_id=author.id,
        )
        assert card["publication_scope"] == "feed"
        assert card["is_public_feed"] is True
        assert card["is_profile_visible"] is True
        assert card["prompt"] == "secret source prompt"
        assert str(card["result_url"]).startswith(FeedStaticStorage.public_prefix() + "/")
        assert card["media"][0]["storage"] == "static"


@pytest.mark.asyncio
async def test_publish_fails_closed_when_static_persistence_fails(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async with SessionFactory() as session:
        author = await _user(session, "Pending")
        generation = await _pending_generation(session, author)

        async def fail_persist(*_args, **_kwargs):  # type: ignore[no-untyped-def]
            raise FeedStaticStorageError("provider unavailable")

        monkeypatch.setattr(FeedStaticStorage, "persist_urls", fail_persist)
        with pytest.raises(FeedMediaUnavailableError):
            await FeedService.share_to_feed(
                session,
                generation_id=generation.id,
                owner_user_id=author.id,
                publication_scope="feed",
            )

        await session.refresh(generation)
        assert generation.publication_scope == "private"
        assert generation.is_public_feed is False
        assert generation.is_profile_visible is False
        assert generation.feed_published_at is None


@pytest.mark.asyncio
async def test_publish_copies_ready_server_local_media_to_feed_static(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media_root = tmp_path / "private-media"
    feed_root = tmp_path / "feed-static"
    monkeypatch.setenv("MEDIA_LOCAL_ROOT", str(media_root))
    monkeypatch.setenv("FEED_STATIC_ROOT", str(feed_root))
    monkeypatch.setattr(settings, "public_base_url", "https://roxy.example")

    async def reject_self_http(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("server-local publication must not use self-HTTP")

    monkeypatch.setattr(FeedStaticStorage, "_download_external", reject_self_http)

    async with SessionFactory() as session:
        author = await _user(session, "Local media")
        generation = await _pending_generation(session, author)
        key = f"generations/{author.id}/{generation.id}/000-owned.jpg"
        source = tmp_path / "provider-result.jpg"
        source.write_bytes(_fixture_media_bytes(".jpg"))
        owned_path = LocalMediaStorage.persist_file(source, key=key)
        asset = MediaAsset(
            generation_id=generation.id,
            user_id=author.id,
            ordinal=0,
            source_url="neironych://image/test-task",
            status="ready",
            bucket=LOCAL_MEDIA_BUCKET,
            object_key=key,
            content_type="image/jpeg",
            size_bytes=owned_path.stat().st_size,
        )
        session.add(asset)
        await session.flush()
        relative_private_url = LocalMediaStorage.signed_view_url(asset_id=asset.id, key=key)
        private_url = f"https://roxy.example{relative_private_url}"
        generation.result_url = private_url
        generation.parameters = {
            "_model_id": "nano-banana-pro",
            "_result_urls": [private_url],
        }
        await session.commit()

        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
        )
        await session.commit()
        await session.refresh(generation)

        assert generation.publication_scope == "feed"
        assert generation.result_url is not None
        assert FeedStaticStorage.is_local_url(generation.result_url)
        published_path = FeedStaticStorage.path_for_url(generation.result_url)
        assert published_path is not None
        assert published_path.read_bytes() == source.read_bytes()
        assert published_path.is_relative_to(feed_root.resolve())
        assert owned_path.read_bytes() == source.read_bytes()


@pytest.mark.asyncio
async def test_publish_fails_closed_when_any_server_local_key_is_unsafe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media_root = tmp_path / "private-media"
    feed_root = tmp_path / "feed-static"
    monkeypatch.setenv("MEDIA_LOCAL_ROOT", str(media_root))
    monkeypatch.setenv("FEED_STATIC_ROOT", str(feed_root))

    async with SessionFactory() as session:
        author = await _user(session, "Unsafe local media")
        generation = await _pending_generation(session, author)
        safe_key = f"generations/{author.id}/{generation.id}/000-owned.jpg"
        source = tmp_path / "provider-result.jpg"
        source.write_bytes(_fixture_media_bytes(".jpg"))
        owned_path = LocalMediaStorage.persist_file(source, key=safe_key)
        safe_asset = MediaAsset(
            generation_id=generation.id,
            user_id=author.id,
            ordinal=0,
            source_url="neironych://image/safe-result",
            status="ready",
            bucket=LOCAL_MEDIA_BUCKET,
            object_key=safe_key,
            content_type="image/jpeg",
            size_bytes=owned_path.stat().st_size,
        )
        unsafe_asset = MediaAsset(
            generation_id=generation.id,
            user_id=author.id,
            ordinal=1,
            source_url="neironych://image/unsafe-result",
            status="ready",
            bucket=LOCAL_MEDIA_BUCKET,
            object_key=f"../escape-{generation.id}.jpg",
            content_type="image/jpeg",
            size_bytes=owned_path.stat().st_size,
        )
        session.add_all([safe_asset, unsafe_asset])
        await session.flush()
        private_url = LocalMediaStorage.signed_view_url(
            asset_id=safe_asset.id,
            key=safe_key,
        )
        generation.result_url = private_url
        generation.parameters = {
            "_model_id": "nano-banana-pro",
            "_result_urls": [private_url],
        }
        await session.commit()

        with pytest.raises(FeedMediaUnavailableError):
            await FeedService.share_to_feed(
                session,
                generation_id=generation.id,
                owner_user_id=author.id,
                publication_scope="feed",
            )

        await session.refresh(generation)
        assert generation.publication_scope == "private"
        assert not list(feed_root.glob(f"{generation.id}-*"))


@pytest.mark.asyncio
async def test_publish_waits_for_complete_owned_result_set_before_using_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media_root = tmp_path / "private-media"
    feed_root = tmp_path / "feed-static"
    monkeypatch.setenv("MEDIA_LOCAL_ROOT", str(media_root))
    monkeypatch.setenv("FEED_STATIC_ROOT", str(feed_root))
    provider_urls = [
        "https://provider.example/one.jpg",
        "https://provider.example/two.jpg",
    ]
    downloaded: list[str] = []

    async def fake_download(_cls, url: str):  # type: ignore[no-untyped-def]
        downloaded.append(url)
        data = _fixture_media_bytes(".jpg") + url.encode("utf-8")
        path = feed_root / f".provider-{len(downloaded)}.part"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path, ".jpg", "image/jpeg", len(data), hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(FeedStaticStorage, "_download_external", classmethod(fake_download))

    async with SessionFactory() as session:
        author = await _user(session, "Partial owned media")
        generation = await _pending_generation(session, author)
        generation.result_url = provider_urls[0]
        generation.parameters = {
            "_model_id": "nano-banana-pro",
            "_result_urls": provider_urls,
        }
        key = f"generations/{author.id}/{generation.id}/000-owned.jpg"
        source = tmp_path / "owned-result.jpg"
        source.write_bytes(_fixture_media_bytes(".jpg"))
        owned_path = LocalMediaStorage.persist_file(source, key=key)
        session.add_all(
            [
                MediaAsset(
                    generation_id=generation.id,
                    user_id=author.id,
                    ordinal=0,
                    source_url=provider_urls[0],
                    status="ready",
                    bucket=LOCAL_MEDIA_BUCKET,
                    object_key=key,
                    content_type="image/jpeg",
                    size_bytes=owned_path.stat().st_size,
                ),
                MediaAsset(
                    generation_id=generation.id,
                    user_id=author.id,
                    ordinal=1,
                    source_url=provider_urls[1],
                    status="pending",
                ),
            ]
        )
        await session.commit()

        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
        )
        await session.commit()
        await session.refresh(generation)

        assert downloaded == provider_urls
        assert len(generation.parameters["_result_urls"]) == 2


@pytest.mark.asyncio
async def test_publish_translates_local_storage_oserror_to_media_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MEDIA_LOCAL_ROOT", str(tmp_path / "private-media"))
    monkeypatch.setenv("FEED_STATIC_ROOT", str(tmp_path / "feed-static"))
    monkeypatch.setattr(settings, "public_base_url", "https://roxy.example")

    async with SessionFactory() as session:
        author = await _user(session, "Unavailable feed disk")
        generation = await _pending_generation(session, author)
        key = f"generations/{author.id}/{generation.id}/000-owned.jpg"
        asset = MediaAsset(
            generation_id=generation.id,
            user_id=author.id,
            ordinal=0,
            source_url="neironych://image/disk-error",
            status="ready",
            bucket=LOCAL_MEDIA_BUCKET,
            object_key=key,
            content_type="image/jpeg",
            size_bytes=123,
        )
        session.add(asset)
        await session.flush()
        relative_private_url = LocalMediaStorage.signed_view_url(asset_id=asset.id, key=key)
        private_url = f"https://roxy.example{relative_private_url}"
        generation.result_url = private_url
        generation.parameters = {
            "_model_id": "nano-banana-pro",
            "_result_urls": [private_url],
        }
        await session.commit()

        persistence_calls: list[list[str | Path]] = []

        async def fail_local_persistence(  # type: ignore[no-untyped-def]
            sources,
            **_kwargs,
        ):
            persistence_calls.append(sources)
            if not sources or not isinstance(sources[0], Path):
                raise AssertionError("signed server media must not use self-HTTP fallback")
            raise OSError("feed volume is unavailable")

        monkeypatch.setattr(FeedStaticStorage, "persist_sources", fail_local_persistence)

        with pytest.raises(FeedMediaUnavailableError):
            await FeedService.share_to_feed(
                session,
                generation_id=generation.id,
                owner_user_id=author.id,
                publication_scope="feed",
            )

        await session.refresh(generation)
        assert generation.publication_scope == "private"
        assert len(persistence_calls) == 1


@pytest.mark.asyncio
async def test_completed_video_generation_publishes_with_video_result() -> None:
    async with SessionFactory() as session:
        author = await _user(session, "Video")
        generation = await _ready_generation(
            session,
            author,
            kind="text_to_video",
            suffix=".mp4",
            content_type="video/mp4",
        )
        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
        )
        await session.commit()
        card = await FeedService.get_feed_generation_card(
            session,
            generation_id=generation.id,
            viewer_user_id=author.id,
        )
        assert card["gen_type"] == "text_to_video"
        assert str(card["result_url"]).endswith(".mp4")
        assert card["media"][0]["content_type"] == "video/mp4"
        assert card["media"][0]["storage"] == "static"


@pytest.mark.asyncio
async def test_profile_only_is_excluded_from_discovery_but_in_author_profile() -> None:
    async with SessionFactory() as session:
        author = await _user(session, "Profile")
        generation = await _ready_generation(session, author)
        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="profile",
        )
        await session.commit()

        public_rows = await FeedService.get_feed_generations(session, sort="recent")
        assert generation.id not in {row.id for row in public_rows}
        profile_rows = await FeedService.get_user_feed_generations(
            session,
            author_user_id=author.id,
            profile_visible_only=True,
        )
        assert generation.id in {row.id for row in profile_rows}
        with pytest.raises(FeedNotFoundError):
            await FeedService.get_feed_generation_card(
                session,
                generation_id=generation.id,
                viewer_user_id=author.id,
            )
        card = await FeedService.get_profile_generation_card(
            session,
            generation_id=generation.id,
            viewer_user_id=author.id,
        )
        assert card["publication_scope"] == "profile"
        assert card["surface"] == "profile"


@pytest.mark.asyncio
async def test_adult_feed_request_is_downgraded_to_profile() -> None:
    async with SessionFactory() as session:
        author = await _user(session, "Adult")
        generation = await _ready_generation(session, author, adult=True)
        published = await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
        )
        await session.commit()
        assert published.publication_scope == "profile"
        assert published.is_public_feed is False
        assert published.is_profile_visible is True
        rows = await FeedService.get_feed_generations(session)
        assert generation.id not in {row.id for row in rows}


@pytest.mark.asyncio
async def test_derivative_cannot_publish_feed_or_prompt_library_and_hides_source_data() -> None:
    async with SessionFactory() as session:
        source_author = await _user(session, "Source")
        remix_author = await _user(session, "Remixer")
        source = await _ready_generation(session, source_author, prompt="private source prompt")
        await FeedService.share_to_feed(
            session,
            generation_id=source.id,
            owner_user_id=source_author.id,
            publication_scope="feed",
            prompt_visible=True,
            references_visible=True,
        )
        await session.commit()

        derivative = await _ready_generation(
            session,
            remix_author,
            source_feed_gen_id=source.id,
            prompt="private source prompt",
        )
        with pytest.raises(FeedDerivativePublicationError):
            await FeedService.share_to_feed(
                session,
                generation_id=derivative.id,
                owner_user_id=remix_author.id,
                publication_scope="feed",
                prompt_visible=True,
                references_visible=True,
            )
        with pytest.raises(FeedDerivativePublicationError):
            FeedService.assert_prompt_library_publishable(derivative)

        await FeedService.share_to_feed(
            session,
            generation_id=derivative.id,
            owner_user_id=remix_author.id,
            publication_scope="profile",
            prompt_visible=True,
            references_visible=True,
        )
        await session.commit()
        card = await FeedService.get_profile_generation_card(
            session,
            generation_id=derivative.id,
            viewer_user_id=source_author.id,
        )
        assert card["prompt"] == ""
        assert card["prompt_hidden"] is True
        assert card["prompt_actions_allowed"] is False
        assert card["reference_images"] == []
        assert card["reference_videos"] == []
        assert card["references_hidden"] is True
        assert "private source prompt" not in repr(card)
        assert "private-reference" not in repr(card)


@pytest.mark.asyncio
async def test_like_is_idempotent_and_share_increments() -> None:
    async with SessionFactory() as session:
        author = await _user(session, "Author")
        viewer = await _user(session, "Viewer")
        generation = await _ready_generation(session, author)
        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
        )
        await session.commit()

        first = await FeedService.like_feed_generation(
            session,
            generation_id=generation.id,
            user_id=viewer.id,
            surface="feed",
        )
        second = await FeedService.like_feed_generation(
            session,
            generation_id=generation.id,
            user_id=viewer.id,
            surface="feed",
        )
        await session.commit()
        assert first["likes_count"] == 1
        assert second["likes_count"] == 1
        count = await session.scalar(
            select(func.count())
            .select_from(GenerationLike)
            .where(GenerationLike.generation_id == generation.id)
        )
        assert int(count or 0) == 1

        assert await FeedService.increment_feed_share(
            session,
            generation_id=generation.id,
            surface="feed",
        ) == 1
        assert await FeedService.increment_feed_share(
            session,
            generation_id=generation.id,
            surface="feed",
        ) == 2
        await session.commit()


@pytest.mark.asyncio
async def test_comments_are_surface_scoped_and_profile_only_rejects_feed_comment() -> None:
    async with SessionFactory() as session:
        author = await _user(session, "Comments")
        viewer = await _user(session, "Viewer")
        generation = await _ready_generation(session, author)
        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
        )
        await session.commit()

        await FeedService.add_feed_comment(
            session,
            generation_id=generation.id,
            user_id=viewer.id,
            surface="feed",
            text="  hello   <b>feed</b>  ",
        )
        await FeedService.add_feed_comment(
            session,
            generation_id=generation.id,
            user_id=viewer.id,
            surface="profile",
            text="profile comment",
        )
        await session.commit()
        feed_comments = await FeedService.get_feed_comments(
            session,
            generation_id=generation.id,
            surface="feed",
        )
        profile_comments = await FeedService.get_feed_comments(
            session,
            generation_id=generation.id,
            surface="profile",
        )
        assert len(feed_comments) == 1
        assert len(profile_comments) == 1
        assert feed_comments[0]["text"] == "hello &lt;b&gt;feed&lt;/b&gt;"
        assert profile_comments[0]["text"] == "profile comment"

        profile_only = await _ready_generation(session, author)
        await FeedService.share_to_feed(
            session,
            generation_id=profile_only.id,
            owner_user_id=author.id,
            publication_scope="profile",
        )
        await session.commit()
        with pytest.raises(FeedNotFoundError):
            await FeedService.add_feed_comment(
                session,
                generation_id=profile_only.id,
                user_id=viewer.id,
                surface="feed",
                text="not allowed",
            )
        await FeedService.add_feed_comment(
            session,
            generation_id=profile_only.id,
            user_id=viewer.id,
            surface="profile",
            text="allowed",
        )
        await session.commit()
        count = await session.scalar(
            select(func.count())
            .select_from(FeedComment)
            .where(FeedComment.generation_id == profile_only.id)
        )
        assert int(count or 0) == 1


@pytest.mark.asyncio
async def test_history_hiding_does_not_unpublish_feed_item() -> None:
    async with SessionFactory() as session:
        author = await _user(session, "History")
        generation = await _ready_generation(session, author)
        await FeedService.share_to_feed(
            session,
            generation_id=generation.id,
            owner_user_id=author.id,
            publication_scope="feed",
        )
        session.add(
            GenerationHistoryState(
                generation_id=generation.id,
                user_id=author.id,
                hidden_at=datetime.now(UTC),
            )
        )
        await session.commit()
        card = await FeedService.get_feed_generation_card(
            session,
            generation_id=generation.id,
            viewer_user_id=author.id,
        )
        assert card["id"] == str(generation.id)


@pytest.mark.asyncio
async def test_web_only_author_public_profile_feed_by_uuid_keeps_private_works_hidden() -> None:
    from fastapi import HTTPException
    from app.api.v1.feed import profile_feed

    async with SessionFactory() as session:
        author = User(telegram_id=None, first_name="Web author")
        session.add(author)
        await session.flush()
        viewer = await _user(session, "Viewer")
        visible = await _ready_generation(session, author)
        private = await _ready_generation(session, author)
        await FeedService.share_to_feed(session, generation_id=visible.id,
                                        owner_user_id=author.id, publication_scope="profile")
        await session.commit()
        result = await profile_feed(str(author.id), viewer, session, limit=20, offset=0)
        assert result["author"]["id"] == str(author.id)
        assert not result["author"]["referral_code"]
        assert {card["id"] for card in result["items"]} == {str(visible.id)}
        assert str(private.id) not in {card["id"] for card in result["items"]}
        assert not result["items"][0]["author_referral_code"]
        assert (await profile_feed(str(viewer.telegram_id), viewer, session, limit=20, offset=0))["author"]["id"] == str(viewer.id)
        author.is_active = False
        await session.commit()
        with pytest.raises(HTTPException) as exc:
            await profile_feed(str(author.id), viewer, session, limit=20, offset=0)
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_feed_link_keeps_requested_post_or_remix_kind(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from app.api.v1.feed import link
    from app.services.feed_links import parse_feed_deep_link
    from urllib.parse import parse_qs, urlparse

    monkeypatch.setattr(settings, "bot_username", "RoxyExampleBot")
    generation_id = uuid4()
    monkeypatch.setattr(FeedService, "assert_surface_visible", AsyncMock(return_value=SimpleNamespace(id=generation_id)))
    user = SimpleNamespace(telegram_id=123456)
    for kind, expected in [("post", "feed"), ("remix", "remix")]:
        result = await link(generation_id, user, AsyncMock(), kind=kind, surface="feed")
        assert result["kind"] == kind
        payload = parse_qs(urlparse(result["link"]).query)["start"][0]
        parsed = parse_feed_deep_link(payload)
        assert parsed.action == expected and parsed.generation_id == generation_id
    assert (await link(generation_id, SimpleNamespace(telegram_id=None), AsyncMock(), kind="remix", surface="feed"))["link"] is None
