from __future__ import annotations

import html
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import quote, urlparse

from redis.asyncio import Redis
from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.admin_content_models import GenerationModerationState
from app.db.feed_models import FeedComment, FeedRemixEvent
from app.db.media_models import MediaAsset
from app.db.models import Generation, User
from app.db.social_models import GenerationLike
from app.services.generations import GenerationService
from app.services.media_assets import MediaAssetService
from app.services.feed_links import (
    bot_start_link,
    post_payload,
    profile_payload,
    remix_payload,
)
from app.services.model_catalog import ModelCatalog, UnknownModelError
from app.services.feed_static import FeedStaticStorage
from app.services.reference_resolver import (
    PUBLIC_IMAGE_REFERENCE_FIELDS,
    PUBLIC_VIDEO_REFERENCE_FIELDS,
    ReferenceResolver,
)
from app.services.reference_static import ReferenceStaticStorage

FeedSurface = Literal["feed", "profile"]
FeedSort = Literal["recent", "top_day", "top"]
PublicationScope = Literal["private", "profile", "feed"]


class FeedError(ValueError):
    pass


class FeedNotFoundError(LookupError):
    pass


class FeedPublicationError(FeedError):
    pass


class FeedDerivativePublicationError(FeedPublicationError):
    pass


class FeedSurfaceError(FeedError):
    pass


class FeedMediaUnavailableError(FeedPublicationError):
    pass


@dataclass(slots=True)
class _CardPrefetch:
    moderation: dict[uuid.UUID, GenerationModerationState]
    authors: dict[uuid.UUID, User]
    media_assets: dict[uuid.UUID, list[MediaAsset]]
    likes_count: dict[uuid.UUID, int]
    liked_generation_ids: set[uuid.UUID]
    comments_count: dict[uuid.UUID, int]
    remixes_count: dict[uuid.UUID, int]


class FeedService:
    COMMENT_MAX_LENGTH = 300
    # Runtime parity patches still read these class attrs. Keep them as aliases
    # to the shared resolver field set so feed cards and patches agree.
    REFERENCE_IMAGE_KEYS = PUBLIC_IMAGE_REFERENCE_FIELDS
    REFERENCE_VIDEO_KEYS = PUBLIC_VIDEO_REFERENCE_FIELDS
    TRANSIENT_PROVIDER_HOSTS = frozenset(
        {
            "tempfile.redpandaai.co",
            "tempfile.aiquickdraw.com",
        }
    )

    @staticmethod
    def _validate_surface(surface: str) -> FeedSurface:
        if surface not in {"feed", "profile"}:
            raise FeedSurfaceError("Unknown feed surface")
        return surface  # type: ignore[return-value]

    @staticmethod
    def _moderation_visible(state: str | None) -> bool:
        return state != "removed"

    @staticmethod
    def apply_publication_scope(generation: Generation, scope: PublicationScope) -> None:
        """Apply canonical publication scope and its derived compatibility flags."""

        generation.publication_scope = scope
        generation.is_public_feed = scope == "feed"
        generation.is_profile_visible = scope in {"feed", "profile"}

    @classmethod
    def _surface_visible(
        cls,
        generation: Generation,
        *,
        surface: FeedSurface,
        moderation_state: str | None = None,
    ) -> bool:
        if generation.status != "succeeded" or not cls._moderation_visible(moderation_state):
            return False
        if surface == "feed":
            return bool(
                generation.publication_scope == "feed"
                and generation.is_public_feed
                and generation.is_profile_visible
                and not generation.is_adult_content
            )
        return bool(generation.publication_scope in {"feed", "profile"} and generation.is_profile_visible)

    @staticmethod
    def _ready_media_condition() -> Any:
        return exists(
            select(MediaAsset.id).where(
                MediaAsset.generation_id == Generation.id,
                MediaAsset.status == "ready",
                MediaAsset.object_key.is_not(None),
                MediaAsset.bucket.is_not(None),
            )
        )

    @classmethod
    def _is_transient_provider_url(cls, value: Any) -> bool:
        if not isinstance(value, str) or not value.strip():
            return False
        parsed = urlparse(value.strip())
        host = parsed.netloc.lower()
        if not host:
            return False
        return host in cls.TRANSIENT_PROVIDER_HOSTS or any(
            host.endswith(f".{known}") for known in cls.TRANSIENT_PROVIDER_HOSTS
        )

    @staticmethod
    def _is_stable_roxy_media_url(value: str | None) -> bool:
        return ReferenceStaticStorage.is_local_url(value) or FeedStaticStorage.is_local_url(value)

    @classmethod
    def _remix_fallback_url(cls, source: Generation, *, media_type: str) -> str | None:
        candidates: list[str] = []
        result_urls = (source.parameters or {}).get("_result_urls")
        if isinstance(result_urls, list):
            candidates.extend(str(item) for item in result_urls if item)
        if source.result_url:
            candidates.append(str(source.result_url))

        suffixes = (
            (".jpg", ".jpeg", ".png", ".webp", ".gif")
            if media_type == "image"
            else (".mp4", ".mov", ".webm")
        )
        for candidate in dict.fromkeys(candidates):
            path = urlparse(candidate).path.lower()
            if path.endswith(suffixes) and cls._is_stable_roxy_media_url(candidate):
                return candidate
        return None

    @classmethod
    def _replace_transient_remix_references(
        cls,
        parameters: dict[str, Any],
        *,
        source: Generation,
        media_type: str,
    ) -> dict[str, Any]:
        fields = (
            set(PUBLIC_IMAGE_REFERENCE_FIELDS)
            if media_type == "image"
            else set(PUBLIC_VIDEO_REFERENCE_FIELDS)
        )
        fallback = cls._remix_fallback_url(source, media_type=media_type)
        clean = dict(parameters)
        for key, value in list(clean.items()):
            if key not in fields:
                continue
            if isinstance(value, list):
                kept = [item for item in value if not cls._is_transient_provider_url(item)]
                if len(kept) != len(value) and fallback and fallback not in kept:
                    kept.append(fallback)
                if kept:
                    clean[key] = kept
                else:
                    clean.pop(key, None)
                continue
            if cls._is_transient_provider_url(value):
                if fallback:
                    clean[key] = fallback
                else:
                    clean.pop(key, None)
        return clean

    @staticmethod
    async def _has_ready_media(session: AsyncSession, generation_id: uuid.UUID) -> bool:
        return bool(
            await session.scalar(
                select(
                    exists().where(
                        MediaAsset.generation_id == generation_id,
                        MediaAsset.status == "ready",
                        MediaAsset.object_key.is_not(None),
                        MediaAsset.bucket.is_not(None),
                    )
                )
            )
        )

    @staticmethod
    async def _moderation_state(session: AsyncSession, generation_id: uuid.UUID) -> str | None:
        row = await session.get(GenerationModerationState, generation_id)
        return row.state if row is not None else None

    @classmethod
    async def assert_surface_visible(
        cls,
        session: AsyncSession,
        generation_id: uuid.UUID,
        *,
        surface: str,
    ) -> Generation:
        normalized = cls._validate_surface(surface)
        generation = await session.get(Generation, generation_id)
        if generation is None:
            raise FeedNotFoundError("Publication not found")
        moderation_state = await cls._moderation_state(session, generation.id)
        if not cls._surface_visible(generation, surface=normalized, moderation_state=moderation_state):
            raise FeedNotFoundError("Publication not found")
        if not await cls._has_ready_media(session, generation.id):
            raise FeedNotFoundError("Publication media is unavailable")
        return generation

    @classmethod
    async def get_feed_generations(
        cls,
        session: AsyncSession,
        *,
        sort: FeedSort = "recent",
        limit: int = 20,
        offset: int = 0,
    ) -> list[Generation]:
        if sort not in {"recent", "top_day", "top"}:
            raise FeedError("Unknown feed sort")
        limit = max(1, min(limit, 50))
        offset = max(0, min(offset, 100_000))
        likes_count = (
            select(func.count())
            .select_from(GenerationLike)
            .where(GenerationLike.generation_id == Generation.id)
            .correlate(Generation)
            .scalar_subquery()
        )
        remix_count = (
            select(func.count())
            .select_from(FeedRemixEvent)
            .where(FeedRemixEvent.source_generation_id == Generation.id)
            .correlate(Generation)
            .scalar_subquery()
        )
        score = likes_count + Generation.shares_count * 5 + remix_count * 7
        stmt = (
            select(Generation)
            .join(User, User.id == Generation.user_id)
            .outerjoin(GenerationModerationState, GenerationModerationState.generation_id == Generation.id)
            .where(
                Generation.status == "succeeded",
                Generation.publication_scope == "feed",
                Generation.is_public_feed.is_(True),
                Generation.is_profile_visible.is_(True),
                Generation.is_adult_content.is_(False),
                User.is_active.is_(True),
                or_(
                    GenerationModerationState.generation_id.is_(None),
                    GenerationModerationState.state != "removed",
                ),
                cls._ready_media_condition(),
            )
        )
        if sort == "recent":
            stmt = stmt.order_by(Generation.feed_published_at.desc().nullslast(), Generation.id.desc())
        else:
            if sort == "top_day":
                stmt = stmt.where(
                    Generation.feed_published_at >= datetime.now(UTC) - timedelta(hours=24)
                )
            stmt = stmt.order_by(score.desc(), Generation.feed_published_at.desc().nullslast(), Generation.id.desc())
        return list((await session.scalars(stmt.offset(offset).limit(limit))).all())

    @classmethod
    async def get_user_feed_generations(
        cls,
        session: AsyncSession,
        *,
        author_user_id: uuid.UUID,
        profile_visible_only: bool = True,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Generation]:
        limit = max(1, min(limit, 50))
        offset = max(0, min(offset, 100_000))
        stmt = (
            select(Generation)
            .join(User, User.id == Generation.user_id)
            .outerjoin(GenerationModerationState, GenerationModerationState.generation_id == Generation.id)
            .where(
                Generation.user_id == author_user_id,
                Generation.status == "succeeded",
                User.is_active.is_(True),
                or_(
                    GenerationModerationState.generation_id.is_(None),
                    GenerationModerationState.state != "removed",
                ),
                cls._ready_media_condition(),
            )
        )
        if profile_visible_only:
            stmt = stmt.where(
                Generation.is_profile_visible.is_(True),
                Generation.publication_scope.in_(("feed", "profile")),
            )
        return list(
            (
                await session.scalars(
                    stmt.order_by(
                        Generation.feed_published_at.desc().nullslast(),
                        Generation.created_at.desc(),
                    )
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        )

    @classmethod
    async def get_feed_generation_card(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        viewer_user_id: uuid.UUID,
    ) -> dict[str, Any]:
        generation = await cls.assert_surface_visible(session, generation_id, surface="feed")
        return await cls.to_card(session, generation, viewer_user_id=viewer_user_id, surface="feed")

    @classmethod
    async def get_profile_generation_card(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        viewer_user_id: uuid.UUID,
    ) -> dict[str, Any]:
        generation = await cls.assert_surface_visible(session, generation_id, surface="profile")
        return await cls.to_card(session, generation, viewer_user_id=viewer_user_id, surface="profile")

    @staticmethod
    def _provider_result_urls(generation: Generation) -> list[str]:
        raw = (generation.parameters or {}).get("_result_urls")
        values = [str(item) for item in raw] if isinstance(raw, list) else []
        if generation.result_url and generation.result_url not in values:
            values.insert(0, generation.result_url)
        return [item for item in values if item.startswith("https://")]

    @staticmethod
    def _asset_suffix(asset: MediaAsset) -> str:
        name = (asset.object_key or "").rsplit("/", 1)[-1]
        if "." not in name:
            return ""
        suffix = "." + name.rsplit(".", 1)[-1].lower()
        return suffix if 1 < len(suffix) <= 9 else ""

    @classmethod
    async def _media_views(
        cls,
        session: AsyncSession,
        generation: Generation,
        *,
        prefetched_assets: list[MediaAsset] | None = None,
    ) -> list[dict[str, Any]]:
        if prefetched_assets is None:
            assets = list(
                (
                    await session.scalars(
                        select(MediaAsset)
                        .where(
                            MediaAsset.generation_id == generation.id,
                            MediaAsset.status == "ready",
                            MediaAsset.object_key.is_not(None),
                            MediaAsset.bucket.is_not(None),
                        )
                        .order_by(MediaAsset.ordinal)
                    )
                ).all()
            )
        else:
            assets = prefetched_assets
        if assets:
            views: list[dict[str, Any]] = []
            for asset in assets:
                view = dict(MediaAssetService.public_view(asset, server_route=True))
                route = f"/api/v1/media/{asset.id}/public/media{cls._asset_suffix(asset)}"
                view["url"] = route
                view["download_url"] = route
                view["public_url"] = route
                views.append(view)
            return views
        return [
            {
                "id": None,
                "url": url,
                "download_url": url,
                "content_type": None,
                "size_bytes": None,
                "ordinal": index,
            }
            for index, url in enumerate(cls._provider_result_urls(generation))
        ]

    @classmethod
    def _references(cls, generation: Generation) -> tuple[list[str], list[str]]:
        context = ReferenceResolver.generation_context(generation)
        return context.reference_images, context.reference_videos

    @classmethod
    async def _prefetch_card_data(
        cls,
        session: AsyncSession,
        generations: list[Generation],
        *,
        viewer_user_id: uuid.UUID,
        surface: FeedSurface,
    ) -> _CardPrefetch:
        if not generations:
            return _CardPrefetch({}, {}, {}, {}, set(), {}, {})

        generation_ids = [generation.id for generation in generations]
        author_ids = list({generation.user_id for generation in generations})

        moderation_rows = list(
            (
                await session.scalars(
                    select(GenerationModerationState).where(
                        GenerationModerationState.generation_id.in_(generation_ids)
                    )
                )
            ).all()
        )
        authors = list(
            (
                await session.scalars(select(User).where(User.id.in_(author_ids)))
            ).all()
        )
        media_rows = list(
            (
                await session.scalars(
                    select(MediaAsset)
                    .where(
                        MediaAsset.generation_id.in_(generation_ids),
                        MediaAsset.status == "ready",
                        MediaAsset.object_key.is_not(None),
                        MediaAsset.bucket.is_not(None),
                    )
                    .order_by(MediaAsset.generation_id, MediaAsset.ordinal)
                )
            ).all()
        )
        like_rows = list(
            (
                await session.execute(
                    select(GenerationLike.generation_id, func.count())
                    .where(GenerationLike.generation_id.in_(generation_ids))
                    .group_by(GenerationLike.generation_id)
                )
            ).all()
        )
        liked_generation_ids = set(
            (
                await session.scalars(
                    select(GenerationLike.generation_id).where(
                        GenerationLike.generation_id.in_(generation_ids),
                        GenerationLike.user_id == viewer_user_id,
                    )
                )
            ).all()
        )
        comment_rows = list(
            (
                await session.execute(
                    select(FeedComment.generation_id, func.count())
                    .where(
                        FeedComment.generation_id.in_(generation_ids),
                        FeedComment.surface == surface,
                    )
                    .group_by(FeedComment.generation_id)
                )
            ).all()
        )
        remix_rows = list(
            (
                await session.execute(
                    select(FeedRemixEvent.source_generation_id, func.count())
                    .where(FeedRemixEvent.source_generation_id.in_(generation_ids))
                    .group_by(FeedRemixEvent.source_generation_id)
                )
            ).all()
        )

        media_assets: dict[uuid.UUID, list[MediaAsset]] = {}
        for asset in media_rows:
            media_assets.setdefault(asset.generation_id, []).append(asset)

        return _CardPrefetch(
            moderation={row.generation_id: row for row in moderation_rows},
            authors={row.id: row for row in authors},
            media_assets=media_assets,
            likes_count={generation_id: int(count or 0) for generation_id, count in like_rows},
            liked_generation_ids=liked_generation_ids,
            comments_count={generation_id: int(count or 0) for generation_id, count in comment_rows},
            remixes_count={generation_id: int(count or 0) for generation_id, count in remix_rows},
        )

    @classmethod
    async def to_card(
        cls,
        session: AsyncSession,
        generation: Generation,
        *,
        viewer_user_id: uuid.UUID,
        surface: str,
        prefetched: _CardPrefetch | None = None,
    ) -> dict[str, Any]:
        normalized_surface = cls._validate_surface(surface)
        if prefetched is None:
            moderation = await session.get(GenerationModerationState, generation.id)
            author = await session.get(User, generation.user_id)
            media = await cls._media_views(session, generation)
            like_count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(GenerationLike)
                        .where(GenerationLike.generation_id == generation.id)
                    )
                )
                or 0
            )
            liked_by_me = (await session.get(GenerationLike, (generation.id, viewer_user_id))) is not None
            comments_count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(FeedComment)
                        .where(
                            FeedComment.generation_id == generation.id,
                            FeedComment.surface == normalized_surface,
                        )
                    )
                )
                or 0
            )
            remixes = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(FeedRemixEvent)
                        .where(FeedRemixEvent.source_generation_id == generation.id)
                    )
                )
                or 0
            )
        else:
            moderation = prefetched.moderation.get(generation.id)
            author = prefetched.authors.get(generation.user_id)
            media = await cls._media_views(
                session,
                generation,
                prefetched_assets=prefetched.media_assets.get(generation.id, []),
            )
            like_count = prefetched.likes_count.get(generation.id, 0)
            liked_by_me = generation.id in prefetched.liked_generation_ids
            comments_count = prefetched.comments_count.get(generation.id, 0)
            remixes = prefetched.remixes_count.get(generation.id, 0)

        moderation_state = moderation.state if moderation else None
        if not cls._surface_visible(generation, surface=normalized_surface, moderation_state=moderation_state):
            raise FeedNotFoundError("Publication not found")
        if author is None or not author.is_active:
            raise FeedNotFoundError("Publication author not found")
        if not media:
            raise FeedNotFoundError("Publication media is unavailable")
        derivative = generation.source_feed_gen_id is not None
        prompt_hidden = derivative or not generation.feed_prompt_visible
        references_hidden = derivative or not generation.feed_references_visible
        reference_images, reference_videos = cls._references(generation)
        if references_hidden:
            reference_images = []
            reference_videos = []
        result_urls = [str(item["url"]) for item in media if item.get("url")]
        model_id = str((generation.parameters or {}).get("_model_id") or "") or None
        return {
            "id": str(generation.id),
            "task_id": str(generation.id),
            "user_id": str(generation.user_id),
            "model": model_id,
            "gen_type": generation.kind,
            "result_url": result_urls[0] if result_urls else None,
            "result_urls": result_urls,
            "preview_url": result_urls[0] if result_urls else None,
            "media": media,
            "prompt": "" if prompt_hidden else generation.prompt,
            "prompt_hidden": prompt_hidden,
            "prompt_actions_allowed": bool(not derivative and not prompt_hidden),
            "reference_images": reference_images,
            "reference_videos": reference_videos,
            "references_hidden": references_hidden,
            "likes_count": like_count,
            "liked_by_me": liked_by_me,
            "shares_count": int(generation.shares_count or 0),
            "comments_count": comments_count,
            "remixes": remixes,
            "author": {
                "id": str(author.id),
                "telegram_id": author.telegram_id,
                "username": author.username,
                "display_name": " ".join(
                    part for part in (author.first_name, author.last_name or "") if part
                ).strip()
                or author.username
                or "Пользователь Ксю",
            },
            "author_referral_code": str(author.telegram_id) if author.telegram_id is not None else "",
            "author_photo_url": None,
            "is_mine": generation.user_id == viewer_user_id,
            "feed_blurred": bool(moderation and moderation.state == "blurred"),
            "feed_prompt_visible": bool(generation.feed_prompt_visible and not derivative),
            "feed_references_visible": bool(generation.feed_references_visible and not derivative),
            "publication_scope": generation.publication_scope,
            "is_profile_visible": generation.is_profile_visible,
            "is_public_feed": generation.is_public_feed,
            "feed_interactions_enabled": (
                generation.publication_scope == "feed"
                if normalized_surface == "feed"
                else generation.is_profile_visible and generation.publication_scope in {"feed", "profile"}
            ),
            "surface": normalized_surface,
            "source_feed_gen_id": (
                str(generation.source_feed_gen_id) if generation.source_feed_gen_id else None
            ),
            "feed_published_at": (
                generation.feed_published_at.isoformat() if generation.feed_published_at else None
            ),
        }

    @classmethod
    async def cards_for_generations(
        cls,
        session: AsyncSession,
        generations: list[Generation],
        *,
        viewer_user_id: uuid.UUID,
        surface: str,
    ) -> list[dict[str, Any]]:
        normalized_surface = cls._validate_surface(surface)
        prefetched = await cls._prefetch_card_data(
            session,
            generations,
            viewer_user_id=viewer_user_id,
            surface=normalized_surface,
        )
        cards: list[dict[str, Any]] = []
        for generation in generations:
            try:
                cards.append(
                    await cls.to_card(
                        session,
                        generation,
                        viewer_user_id=viewer_user_id,
                        surface=normalized_surface,
                        prefetched=prefetched,
                    )
                )
            except FeedNotFoundError:
                continue
        return cards

    @classmethod
    async def share_to_feed(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        owner_user_id: uuid.UUID,
        publication_scope: str,
        prompt_visible: bool = False,
        references_visible: bool = False,
    ) -> Generation:
        if publication_scope not in {"profile", "feed"}:
            raise FeedPublicationError("Publication scope must be profile or feed")
        generation = await session.scalar(
            select(Generation)
            .where(Generation.id == generation_id, Generation.user_id == owner_user_id)
            .with_for_update()
        )
        if generation is None:
            raise FeedNotFoundError("Generation not found")
        if generation.status != "succeeded":
            raise FeedPublicationError("Only completed generations can be published")
        if not generation.result_url and not cls._provider_result_urls(generation):
            raise FeedMediaUnavailableError("Generation media is not ready for publication")
        scope: PublicationScope = publication_scope  # type: ignore[assignment]
        if generation.source_feed_gen_id is not None and scope == "feed":
            raise FeedDerivativePublicationError("Derivative generations cannot be published to feed")
        if generation.is_adult_content and scope == "feed":
            scope = "profile"
        derivative = generation.source_feed_gen_id is not None
        cls.apply_publication_scope(generation, scope)
        generation.feed_prompt_visible = bool(prompt_visible and not derivative)
        generation.feed_references_visible = bool(references_visible and not derivative)
        generation.feed_published_at = datetime.now(UTC)
        await session.flush()
        return generation

    @classmethod
    async def remove_from_feed(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        owner_user_id: uuid.UUID,
        target_scope: str = "private",
    ) -> Generation:
        if target_scope not in {"private", "profile"}:
            raise FeedPublicationError("Remove target must be private or profile")
        generation = await session.scalar(
            select(Generation)
            .where(Generation.id == generation_id, Generation.user_id == owner_user_id)
            .with_for_update()
        )
        if generation is None:
            raise FeedNotFoundError("Generation not found")
        cls.apply_publication_scope(generation, target_scope)  # type: ignore[arg-type]
        if target_scope == "private":
            generation.feed_prompt_visible = False
            generation.feed_references_visible = False
        await session.flush()
        return generation

    @classmethod
    async def like_feed_generation(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        user_id: uuid.UUID,
        surface: str,
    ) -> dict[str, Any]:
        await cls.assert_surface_visible(session, generation_id, surface=surface)
        await session.execute(
            pg_insert(GenerationLike)
            .values(generation_id=generation_id, user_id=user_id)
            .on_conflict_do_nothing(index_elements=[GenerationLike.generation_id, GenerationLike.user_id])
        )
        await session.flush()
        count = int(
            (
                await session.scalar(
                    select(func.count())
                    .select_from(GenerationLike)
                    .where(GenerationLike.generation_id == generation_id)
                )
            )
            or 0
        )
        return {"liked_by_me": True, "likes_count": count}

    @classmethod
    async def unlike_feed_generation(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        user_id: uuid.UUID,
        surface: str,
    ) -> dict[str, Any]:
        await cls.assert_surface_visible(session, generation_id, surface=surface)
        await session.execute(
            delete(GenerationLike).where(
                GenerationLike.generation_id == generation_id,
                GenerationLike.user_id == user_id,
            )
        )
        await session.flush()
        count = int(
            (
                await session.scalar(
                    select(func.count())
                    .select_from(GenerationLike)
                    .where(GenerationLike.generation_id == generation_id)
                )
            )
            or 0
        )
        return {"liked_by_me": False, "likes_count": count}

    @classmethod
    async def increment_feed_share(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        surface: str,
    ) -> int:
        await cls.assert_surface_visible(session, generation_id, surface=surface)
        generation = await session.scalar(select(Generation).where(Generation.id == generation_id).with_for_update())
        if generation is None:
            raise FeedNotFoundError("Publication not found")
        generation.shares_count = int(generation.shares_count or 0) + 1
        await session.flush()
        return generation.shares_count

    @classmethod
    async def record_share(cls, session: AsyncSession, generation: Generation) -> None:
        generation.shares_count = int(generation.shares_count or 0) + 1
        await session.flush()

    @classmethod
    async def get_feed_comments(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        surface: str,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        normalized = cls._validate_surface(surface)
        await cls.assert_surface_visible(session, generation_id, surface=normalized)
        rows = list(
            (
                await session.execute(
                    select(FeedComment, User)
                    .join(User, User.id == FeedComment.user_id)
                    .where(
                        FeedComment.generation_id == generation_id,
                        FeedComment.surface == normalized,
                        User.is_active.is_(True),
                    )
                    .order_by(FeedComment.created_at.desc())
                    .offset(max(0, offset))
                    .limit(max(1, min(limit, 100)))
                )
            ).all()
        )
        return [
            {
                "id": str(comment.id),
                "generation_id": str(comment.generation_id),
                "user_id": str(comment.user_id),
                "surface": comment.surface,
                "text": comment.text,
                "created_at": comment.created_at.isoformat(),
                "author": {
                    "id": str(author.id),
                    "username": author.username,
                    "display_name": author.first_name or author.username or "Пользователь Ксю",
                },
            }
            for comment, author in rows
        ]

    @classmethod
    async def comments(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        surface: str,
        viewer_user_id: uuid.UUID,
    ) -> list[dict[str, Any]]:
        rows = await cls.get_feed_comments(session, generation_id=generation_id, surface=surface, limit=100)
        return [{**row, "is_mine": row["user_id"] == str(viewer_user_id)} for row in rows]

    @classmethod
    async def add_feed_comment(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        user_id: uuid.UUID,
        surface: str,
        text: str,
    ) -> FeedComment:
        normalized = cls._validate_surface(surface)
        await cls.assert_surface_visible(session, generation_id, surface=normalized)
        clean = " ".join(text.strip().split())
        if not clean:
            raise FeedError("Comment cannot be empty")
        if len(clean) > cls.COMMENT_MAX_LENGTH:
            raise FeedError(f"Comment is limited to {cls.COMMENT_MAX_LENGTH} characters")
        item = FeedComment(
            generation_id=generation_id,
            user_id=user_id,
            surface=normalized,
            text=html.escape(clean, quote=False),
        )
        session.add(item)
        await session.flush()
        return item

    @classmethod
    async def add_comment(
        cls,
        session: AsyncSession,
        *,
        generation_id: uuid.UUID,
        user_id: uuid.UUID,
        surface: str,
        text: str,
    ) -> dict[str, Any]:
        row = await cls.add_feed_comment(
            session,
            generation_id=generation_id,
            user_id=user_id,
            surface=surface,
            text=text,
        )
        return {
            "id": str(row.id),
            "user_id": str(row.user_id),
            "text": row.text,
            "created_at": row.created_at.isoformat(),
            "is_mine": True,
            "author": "Вы",
        }

    @staticmethod
    def assert_prompt_library_publishable(generation: Generation) -> None:
        if generation.source_feed_gen_id is not None:
            raise FeedDerivativePublicationError("Derivative generations cannot be published to prompt library")

    @classmethod
    async def remix(
        cls,
        session: AsyncSession,
        redis: Redis,
        *,
        source_generation_id: uuid.UUID,
        remix_author_id: uuid.UUID,
        surface: str,
    ) -> Generation:
        source = await cls.assert_surface_visible(session, source_generation_id, surface=surface)
        model_id = str((source.parameters or {}).get("_model_id") or "")
        if not model_id:
            raise FeedError("Source model is not reusable")
        if model_id == "happywan":
            raise FeedError("Откройте редактор повтора и добавьте свои референсы")
        try:
            spec = ModelCatalog.get(model_id)
        except UnknownModelError as exc:
            raise FeedError("Source model is no longer available") from exc
        allowed = set(spec.known_fields)
        source_parameters = {
            key: value
            for key, value in dict(source.parameters or {}).items()
            if not key.startswith("_") and key in allowed and key != "prompt"
        }
        source_parameters = cls._replace_transient_remix_references(
            source_parameters,
            source=source,
            media_type=spec.media_type,
        )
        generation = await GenerationService.create(
            session,
            redis,
            user_id=remix_author_id,
            model_id=model_id,
            prompt=source.prompt,
            input_url=source.input_url,
            parameters=source_parameters,
            billing_seconds=(source.parameters or {}).get("_billing_seconds"),
            source_feed_gen_id=source.id,
            parent_generation_id=source.id,
            action_type="remix",
        )
        session.add(
            FeedRemixEvent(
                source_generation_id=source.id,
                remix_generation_id=generation.id,
                source_author_id=source.user_id,
                remix_author_id=remix_author_id,
                credits_spent=Decimal(generation.cost_rox),
            )
        )
        await session.commit()
        return generation

    @classmethod
    async def create_remix(
        cls,
        session: AsyncSession,
        redis: Redis,
        *,
        source_generation_id: uuid.UUID,
        user_id: uuid.UUID,
        prompt: str | None = None,
    ) -> Generation:
        source = await cls.assert_surface_visible(session, source_generation_id, surface="feed")
        if prompt and prompt.strip():
            source.prompt = prompt.strip()
        return await cls.remix(
            session,
            redis,
            source_generation_id=source_generation_id,
            remix_author_id=user_id,
            surface="feed",
        )

    @classmethod
    def post_deep_link(cls, generation_id: uuid.UUID, author_referral_code: str) -> str | None:
        payload = post_payload(generation_id, author_referral_code)
        return bot_start_link(payload)

    @classmethod
    def share_payload(cls, generation: Generation, author_telegram_id: int | None) -> dict[str, object]:
        """Post-publish share payload for author-side success/share screens.

        ``link`` opens the post preview in the bot chat (``start``), ``share_url`` is a ready ``t.me/share/url`` link
        for Telegram-native sharing and ``copy_link`` is the value a user copies
        into any messenger.
        """

        link = (
            cls.post_deep_link(generation.id, str(author_telegram_id))
            if author_telegram_id is not None else None
        )
        share_text = f"Посмотри мою работу в ROXY ✨\n{link}" if link else "Посмотри мою работу в ROXY ✨"
        share_url = None
        if link:
            share_url = (
                "https://t.me/share/url"
                f"?url={quote(link, safe='')}&text={quote(share_text, safe='')}"
            )
        return {
            "link": link,
            "share_url": share_url,
            "share_text": share_text,
            "copy_link": link,
        }

    @classmethod
    def profile_deep_link(cls, author_referral_code: str) -> str | None:
        payload = profile_payload(author_referral_code)
        return bot_start_link(payload)

    @classmethod
    def remix_deep_link(cls, generation_id: uuid.UUID, author_referral_code: str) -> str | None:
        payload = remix_payload(generation_id, author_referral_code)
        return bot_start_link(payload)

    @classmethod
    async def author_by_profile_key(cls, session: AsyncSession, profile_key: str) -> User:
        """Public profile feeds accept canonical UUID or legacy Telegram referral."""
        # Keep numeric legacy referral codes unambiguous (UUID accepts 32 digits).
        if profile_key.isdecimal():
            return await cls.author_by_referral_code(session, profile_key)
        try:
            author_id = uuid.UUID(profile_key)
        except (ValueError, AttributeError) as exc:
            raise FeedNotFoundError("Profile not found") from exc
        author = await session.scalar(
            select(User).where(User.id == author_id, User.is_active.is_(True))
        )
        if author is None:
            raise FeedNotFoundError("Profile not found")
        return author

    @staticmethod
    async def author_by_referral_code(session: AsyncSession, referral_code: str) -> User:
        try:
            telegram_id = int(referral_code)
        except ValueError as exc:
            raise FeedNotFoundError("Profile not found") from exc
        author = await session.scalar(
            select(User).where(User.telegram_id == telegram_id, User.is_active.is_(True))
        )
        if author is None:
            raise FeedNotFoundError("Profile not found")
        return author
