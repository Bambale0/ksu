from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InlineKeyboardMarkup, InputMediaPhoto
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.media_models import MediaAsset
from app.db.models import Generation
from app.services.local_media_storage import LocalMediaStorage
from app.services.media_assets import MediaIngestError, MediaIngestService
from app.services.music_media import MusicMediaIngestService
from app.services.object_storage import ObjectStorage, ObjectStorageNotConfigured

logger = logging.getLogger(__name__)


class GenerationMediaPending(RuntimeError):
    """Durable media exists but its ingest job has not completed yet."""


def _suffix(value: str | None) -> str:
    if not value:
        return ".bin"
    suffix = Path(value.split("?", 1)[0]).suffix.lower()
    if not suffix or len(suffix) > 9:
        return ".bin"
    return suffix


def _filename(generation: Generation, path: Path) -> str:
    suffix = path.suffix.lower() or ".bin"
    return f"generation-{generation.id}{suffix}"


def _is_media_delivery_bad_request(exc: TelegramBadRequest) -> bool:
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "failed to get http url content",
            "wrong type of the web page content",
            "wrong file identifier/http url specified",
            "webpage curl failed",
            "too big for a photo",
        )
    )


async def _generation_asset(
    session: AsyncSession,
    generation: Generation,
) -> MediaAsset | None:
    return await session.scalar(
        select(MediaAsset)
        .where(
            MediaAsset.generation_id == generation.id,
            MediaAsset.user_id == generation.user_id,
        )
        .order_by(MediaAsset.ordinal.asc())
        .limit(1)
    )


async def _send_native(  # type: ignore[no-untyped-def]
    bot: Bot,
    *,
    chat_id: int,
    media_type: str,
    media,
    caption: str,
    reply_markup: InlineKeyboardMarkup | None,
):
    if media_type == "video":
        return await bot.send_video(
            chat_id=chat_id,
            video=media,
            caption=caption,
            reply_markup=reply_markup,
            supports_streaming=True,
        )
    if media_type == "audio":
        return await bot.send_audio(
            chat_id=chat_id,
            audio=media,
            caption=caption,
            reply_markup=reply_markup,
        )
    return await bot.send_photo(
        chat_id=chat_id,
        photo=media,
        caption=caption,
        reply_markup=reply_markup,
    )


async def _download_original(
    *,
    generation: Generation,
    media_type: str,
    result_url: str,
    ready_asset: MediaAsset | None,
    storage: ObjectStorage | None,
) -> Path:
    if (
        ready_asset is not None
        and ready_asset.object_key
        and ready_asset.bucket
        and LocalMediaStorage.is_local_bucket(ready_asset.bucket)
    ):
        handle = tempfile.NamedTemporaryFile(
            prefix="ksu-telegram-generation-",
            suffix=_suffix(ready_asset.object_key),
            delete=False,
        )
        path = Path(handle.name)
        handle.close()
        try:
            source = LocalMediaStorage.path_for_key(ready_asset.object_key)
            if not source.is_file() or source.stat().st_size <= 0:
                raise RuntimeError("Durable local generation media is missing or empty")
            await asyncio.to_thread(shutil.copyfile, source, path)
            return path
        except Exception as exc:  # noqa: BLE001 - provider source is the secondary recovery path
            path.unlink(missing_ok=True)
            logger.warning(
                "generation_notification_durable_media_read_failed",
                extra={
                    "generation_id": str(generation.id),
                    "asset_id": str(ready_asset.id),
                    "storage_backend": "local",
                    "error": str(exc),
                },
            )

    if (
        ready_asset is not None
        and storage is not None
        and ready_asset.object_key
        and ready_asset.bucket
    ):
        handle = tempfile.NamedTemporaryFile(
            prefix="ksu-telegram-generation-",
            suffix=_suffix(ready_asset.object_key),
            delete=False,
        )
        path = Path(handle.name)
        handle.close()
        try:
            await storage.download_file(
                path,
                key=ready_asset.object_key,
                bucket=ready_asset.bucket,
            )
            if not path.is_file() or path.stat().st_size <= 0:
                raise RuntimeError("Durable generation media is empty")
            return path
        except Exception as exc:  # noqa: BLE001 - provider source is the secondary recovery path
            path.unlink(missing_ok=True)
            logger.warning(
                "generation_notification_durable_media_read_failed",
                extra={
                    "generation_id": str(generation.id),
                    "asset_id": str(ready_asset.id),
                    "storage_backend": "s3",
                    "error": str(exc),
                },
            )

    try:
        async with asyncio.timeout(settings.notification_media_download_timeout_seconds):
            if media_type == "audio":
                downloaded_audio = await MusicMediaIngestService._download(result_url)
                return downloaded_audio.path
            downloaded = await MediaIngestService._download(result_url)
            return downloaded.path
    except TimeoutError as exc:
        raise MediaIngestError(
            "Provider media download exceeded notification delivery timeout"
        ) from exc


async def send_generation_result_media(  # type: ignore[no-untyped-def]
    bot: Bot,
    *,
    session: AsyncSession,
    chat_id: int,
    generation: Generation,
    media_type: str,
    result_url: str,
    caption: str,
    reply_markup: InlineKeyboardMarkup | None,
):
    """Deliver generated media without silently degrading to text-only.

    Telegram first gets a normal remote-URL send for the fast path. A media
    validation/fetch rejection triggers a server-side original download and
    direct upload. Network errors, rate limits and recipient errors are not
    misclassified as media-format failures and escape immediately to the durable
    notification outbox. Ready durable media in object storage is preferred so
    an expired provider URL cannot break a later retry.
    """

    asset = await _generation_asset(session, generation)
    asset_status = str(getattr(asset, "status", "ready")) if asset is not None else None
    ready_asset = (
        asset
        if asset is not None
        and asset_status == "ready"
        and asset.object_key
        and asset.bucket
        else None
    )
    # Cloud Bot API accepts videos up to 50 MB. For a known larger owned
    # original, skip both uploads and offer the authenticated download page.
    if (
        media_type == "video"
        and ready_asset is not None
        and (getattr(ready_asset, "size_bytes", None) or 0) > 50 * 1024 * 1024
        and reply_markup is not None
        and settings.public_base_url
    ):
        return await bot.send_message(
            chat_id=chat_id,
            text=caption + "\n\nВидео готово. Нажмите «Скачать видео», чтобы сохранить оригинал.",
            reply_markup=reply_markup,
        )

    storage: ObjectStorage | None = None
    remote_url = result_url
    use_remote_fast_path = True
    if ready_asset is not None and ready_asset.object_key and ready_asset.bucket:
        if LocalMediaStorage.is_local_bucket(ready_asset.bucket):
            # The server-local copy is our durable authority. Upload it directly
            # instead of touching a provider URL that may already have expired.
            use_remote_fast_path = False
        else:
            try:
                storage = ObjectStorage()
                remote_url = storage.presign_get(
                    key=ready_asset.object_key,
                    bucket=ready_asset.bucket,
                )
            except ObjectStorageNotConfigured:
                storage = None

    if use_remote_fast_path:
        try:
            return await _send_native(
                bot,
                chat_id=chat_id,
                media_type=media_type,
                media=remote_url,
                caption=caption,
                reply_markup=reply_markup,
            )
        except TelegramBadRequest as exc:
            if not _is_media_delivery_bad_request(exc):
                raise
            logger.info(
                "generation_notification_remote_media_failed",
                extra={
                    "generation_id": str(generation.id),
                    "media_type": media_type,
                    "error": str(exc),
                    "durable_asset": asset is not None,
                    "durable_asset_status": asset_status,
                },
            )

    if asset is not None and asset_status == "pending":
        logger.info(
            "generation_notification_waiting_for_durable_media",
            extra={
                "generation_id": str(generation.id),
                "media_type": media_type,
                "asset_id": str(asset.id),
            },
        )
        raise GenerationMediaPending(
            "durable generation media is still being ingested"
        )

    path = await _download_original(
        generation=generation,
        media_type=media_type,
        result_url=result_url,
        ready_asset=ready_asset,
        storage=storage,
    )
    try:
        local_media = FSInputFile(path, filename=_filename(generation, path))
        try:
            return await _send_native(
                bot,
                chat_id=chat_id,
                media_type=media_type,
                media=local_media,
                caption=caption,
                reply_markup=reply_markup,
            )
        except TelegramBadRequest as exc:
            if not _is_media_delivery_bad_request(exc):
                raise
            logger.info(
                "generation_notification_native_upload_failed",
                extra={
                    "generation_id": str(generation.id),
                    "media_type": media_type,
                    "error": str(exc),
                },
            )
            return await bot.send_document(
                chat_id=chat_id,
                document=FSInputFile(path, filename=_filename(generation, path)),
                caption=caption,
                reply_markup=reply_markup,
            )
    finally:
        path.unlink(missing_ok=True)


async def send_generation_result_image_album(  # type: ignore[no-untyped-def]
    bot: Bot,
    *,
    chat_id: int,
    generation: Generation,
    result_urls: list[str],
    caption: str,
):
    """Deliver several image results as a single Telegram media group.

    Telegram media groups do not accept inline keyboards, so action buttons are
    delivered separately by the notification worker when needed.
    """

    media = [
        InputMediaPhoto(media=url, caption=caption if index == 0 else None)
        for index, url in enumerate(result_urls[:10])
    ]
    try:
        messages = await bot.send_media_group(chat_id=chat_id, media=media)
    except TelegramBadRequest as exc:
        if not _is_media_delivery_bad_request(exc):
            raise
        logger.info(
            "generation_notification_album_remote_media_failed",
            extra={
                "generation_id": str(generation.id),
                "result_count": len(result_urls),
                "error": str(exc),
            },
        )
        return None
    return messages[0] if messages else None
