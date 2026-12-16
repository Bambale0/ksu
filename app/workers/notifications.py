from __future__ import annotations

import asyncio
import html
import httpx
import logging
import re
import time
import uuid
from decimal import Decimal
from urllib.parse import urlencode

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.generation_errors import kling4_public_failure_message, prompt_length_failure_message
from app.core.logging import configure_logging
from app.core.observability import record_worker_heartbeat, request_id_var
from app.db.models import Generation, Notification, User
from app.db.notification_models import NotificationDelivery
from app.db.profile_models import UserPreference
from app.db.session import SessionFactory
from app.services.generation_actions import GenerationActionService
from app.services.model_catalog import ModelCatalog, UnknownModelError
from app.services.neironych_balance_alerts import NeironychBalanceAlertService
from app.services.notifications import NotificationDeliveryService
from app.services.support import SUPPORT_INCOMING_KIND, SupportConversationService
from app.services.generation_progress import GENERATION_PROGRESS_KIND, deliver_generation_progress
from app.services.telegram_generation_media import (
    GenerationMediaPending,
    send_generation_result_image_album,
    send_generation_result_media,
)

logger = logging.getLogger(__name__)
WORKER_NAME = "notification-worker"
# Whole-poll budget includes advisory-lock wait, HTTP and transaction work.
# Per-I/O HTTP timeouts alone do not bound lock contention or slow-drip bodies.
_BALANCE_POLL_TIMEOUT_SECONDS = 10.0

_GENERATION_NOTIFICATION_KINDS = {"generation_succeeded", "generation_failed"}
_PROMPT_TOOL_NOTIFICATION_KINDS = {
    "prompt_tool_photo_succeeded",
    "prompt_tool_video_succeeded",
}
_ADMIN_OPERATIONAL_NOTIFICATION_KINDS = {
    SUPPORT_INCOMING_KIND,
    "creator_partnership_admin_application",
    "neironych_balance_low",
    "neironych_balance_recovered",
}


_CREATOR_APPLICATION_ID_RE = re.compile(
    r"(?m)^Application ID: (?P<application_id>[0-9a-fA-F-]{36})$"
)
_CREATOR_CHANNEL_URL_RE = re.compile(r"(?m)^Ссылка: (?P<url>https://\S+)$")
_CREATOR_USERNAME_RE = re.compile(r"(?m)^Telegram: @(?P<username>[A-Za-z0-9_]{5,32})$")


def _creator_partnership_admin_keyboard(notification: Notification) -> InlineKeyboardMarkup | None:
    if notification.kind != "creator_partnership_admin_application":
        return None
    application_match = _CREATOR_APPLICATION_ID_RE.search(notification.body or "")
    if application_match is None:
        return None

    base_url = settings.public_base_url.rstrip("/")
    if not base_url:
        return None
    application_id = application_match.group("application_id")
    admin_base = f"{base_url}/admin-app/creator-partnership.html"

    def admin_url(action: str | None = None) -> str:
        params = {"application": application_id}
        if action:
            params["action"] = action
        return f"{admin_base}?{urlencode(params)}"

    rows = [
        [
            InlineKeyboardButton(
                text="🛠 Открыть заявку",
                web_app=WebAppInfo(url=admin_url()),
            )
        ],
        [
            InlineKeyboardButton(
                text="✅ Рассмотреть одобрение",
                web_app=WebAppInfo(url=admin_url("approved")),
            ),
            InlineKeyboardButton(
                text="❌ Рассмотреть отказ",
                web_app=WebAppInfo(url=admin_url("rejected")),
            ),
        ],
    ]
    channel_match = _CREATOR_CHANNEL_URL_RE.search(notification.body or "")
    if channel_match is not None:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📣 Открыть площадку",
                    url=channel_match.group("url"),
                )
            ]
        )
    username_match = _CREATOR_USERNAME_RE.search(notification.body or "")
    if username_match is not None:
        rows.append(
            [
                InlineKeyboardButton(
                    text="💬 Написать автору",
                    url=f"https://t.me/{username_match.group('username')}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _support_admin_keyboard(notification: Notification) -> InlineKeyboardMarkup | None:
    if notification.kind != SUPPORT_INCOMING_KIND:
        return None
    match = re.search(r"(?m)^Обращение: ([0-9a-fA-F-]{36})$", notification.body or "")
    base_url = settings.public_base_url.rstrip("/")
    if not match or not base_url:
        return None
    try:
        ticket_id = str(uuid.UUID(match.group(1)))
    except ValueError:
        return None
    url = f"{base_url}/admin-app/?{urlencode({'support_ticket': ticket_id})}"
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Открыть обращение", web_app=WebAppInfo(url=url)),
    ]])


async def _heartbeat(redis: Redis) -> None:
    try:
        await record_worker_heartbeat(redis, WORKER_NAME)
    except RedisError:
        logger.warning("Could not publish notification worker heartbeat")


def _notification_text(notification: Notification) -> str:
    title = notification.title.strip()
    body = notification.body.strip()
    if title and body:
        return f"{title}\n\n{body}"
    return title or body or "У вас новое уведомление."


def _prompt_tool_notification_text(notification: Notification) -> str:
    title = html.escape(notification.title.strip() or "Промпт готов")
    prompt = html.escape(notification.body.strip())
    if not prompt:
        return f"<b>{title}</b>"
    # A language-tagged pre block gets Telegram's native whole-block copy control.
    # This preserves long production prompts that cannot fit CopyTextButton's 256-char limit.
    return f'<b>{title}</b>\n\n<pre><code class="language-text">{prompt}</code></pre>'


def _money(value: Decimal | object) -> str:
    try:
        return f"{Decimal(value):.2f}".rstrip("0").rstrip(".")
    except Exception:  # noqa: BLE001 - notification rendering must never break delivery
        return str(value)


def _generation_result_urls(generation: Generation) -> list[str]:
    raw = (generation.parameters or {}).get("_result_urls")
    result_urls = [str(value).strip() for value in raw] if isinstance(raw, list) else []
    if generation.result_url:
        result_urls.insert(0, str(generation.result_url).strip())
    return list(dict.fromkeys(value for value in result_urls if value.startswith(("https://", "http://"))))


def _generation_model_title(generation: Generation) -> str:
    model_id = str((generation.parameters or {}).get("_model_id") or "").strip()
    if not model_id:
        return "ROXY"
    try:
        return ModelCatalog.get(model_id).title
    except (UnknownModelError, KeyError):
        return model_id


def _generation_media_type(generation: Generation) -> str:
    model_id = str((generation.parameters or {}).get("_model_id") or "").strip()
    if model_id:
        try:
            return ModelCatalog.get(model_id).media_type
        except (UnknownModelError, KeyError):
            pass
    if generation.kind in {"image", "video", "audio"}:
        return generation.kind
    url = generation.result_url or ""
    path = url.split("?", 1)[0].lower()
    if path.endswith((".mp4", ".mov", ".webm")):
        return "video"
    if path.endswith((".mp3", ".wav", ".m4a", ".aac", ".ogg")):
        return "audio"
    return "image"


def _media_count_label(media_type: str, count: int) -> str:
    if media_type == "video":
        return f"{count} видео"
    if media_type == "audio":
        return f"{count} аудио"
    return f"{count} фото"


def _mini_app_url(
    generation_id: uuid.UUID,
    action: str | None = None,
    action_context_id: uuid.UUID | None = None,
) -> str | None:
    if not settings.public_base_url:
        return None
    base = f"{settings.public_base_url.rstrip('/')}/mini-app/"
    if action_context_id:
        return f"{base}?{urlencode({'route': 'generation-action', 'action_context_id': str(action_context_id)})}"
    query_data = {
        "route": "generation-action" if action else "history",
        "generation": str(generation_id),
    }
    if action:
        query_data["action"] = action
    query = urlencode(query_data)
    return f"{base}?{query}"


def _generation_keyboard(
    generation: Generation,
    original_url: str | None = None,
    action_context_ids: dict[str, uuid.UUID] | None = None,
) -> InlineKeyboardMarkup | None:
    rows: list[list[InlineKeyboardButton]] = []

    action_buttons: list[InlineKeyboardButton] = []
    for action in GenerationActionService.available_actions(generation):
        context_id = (action_context_ids or {}).get(action.id)
        action_url = _mini_app_url(generation.id, action.id, context_id)
        if not action_url:
            continue
        action_buttons.append(
            InlineKeyboardButton(
                text=action.label,
                web_app=WebAppInfo(url=action_url),
            )
        )
    for index in range(0, len(action_buttons), 2):
        rows.append(action_buttons[index:index + 2])

    utilities: list[InlineKeyboardButton] = []
    video = _generation_media_type(generation) == "video"
    if video and original_url and settings.public_base_url:
        downloads = f"{settings.public_base_url.rstrip('/')}/mini-app/downloads/"
        url = f"{downloads}?{urlencode({'generation': str(generation.id)})}"
        utilities.append(InlineKeyboardButton(text="📥 Скачать видео", web_app=WebAppInfo(url=url)))
    elif not video and original_url and original_url.startswith(("https://", "http://")):
        utilities.append(InlineKeyboardButton(text="📥 Скачать оригинал", url=original_url))
    app_url = _mini_app_url(generation.id)
    if app_url:
        utilities.append(
            InlineKeyboardButton(
                text="🚀 Открыть в ROXY",
                web_app=WebAppInfo(url=app_url),
            )
        )
    if utilities:
        rows.append(utilities)
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def _ensure_action_contexts(
    session: AsyncSession,
    generation: Generation,
) -> dict[str, uuid.UUID]:
    """Create server-owned action contexts for every delivered action button.

    Best-effort only: the durable notification path must never depend on the
    context store. If the snapshot build fails for any reason we skip the rows
    and keep the classic ``generation`` + ``action`` deep links, which the Mini
    App still resolves server-side on demand.
    """

    from app.services.generation_action_contexts import create_action_context

    if not settings.generation_action_contexts_enabled:
        return {}
    mapped: dict[str, uuid.UUID] = {}
    try:
        for action in GenerationActionService.available_actions(generation):
            context = await create_action_context(
                session,
                user_id=generation.user_id,
                generation=generation,
                action=action.id,
            )
            mapped[action.id] = context.id
    except Exception:  # noqa: BLE001 - delivery is the source of truth
        logger.info(
            "generation_action_contexts_creation_skipped",
            extra={"generation_id": str(generation.id)},
            exc_info=True,
        )
        return {}
    return mapped


def _generation_success_text(generation: Generation, *, result_count: int) -> str:
    media_type = _generation_media_type(generation)
    return (
        "✅ Генерация завершена\n\n"
        f"{_generation_model_title(generation)} · "
        f"{_media_count_label(media_type, result_count)} · {_money(generation.cost_rox)} ROX\n\n"
        f"UUID задачи: {generation.id}\n\n"
        "Результат готов 👇"
    )


def _is_unreachable_chat_error(exc: TelegramBadRequest) -> bool:
    return "chat not found" in str(exc).lower()

def _friendly_generation_error(error: str | None) -> str:
    prompt_length_message = prompt_length_failure_message(error)
    if prompt_length_message:
        return prompt_length_message
    value = (error or "").strip().lower()
    if not value:
        return "Сервис генерации завершил задачу с ошибкой."
    if "timeout" in value or "timed out" in value:
        return "Сервис генерации не успел завершить задачу вовремя."
    if "rate" in value or "429" in value or "too many" in value:
        return "Сервис генерации временно перегружен."
    if "moder" in value or "safety" in value or "content" in value:
        return "Сервис генерации отклонил запрос по правилам контента."
    if "validation" in value or "invalid" in value or "required" in value:
        return "Не удалось выполнить генерацию с выбранными настройками."
    return "Сервис генерации завершил задачу с ошибкой."


def _generation_failure_text(generation: Generation) -> str:
    refund = ""
    try:
        if Decimal(generation.cost_rox) > 0:
            refund = f"\nСписанные {_money(generation.cost_rox)} ROX возвращены на баланс."
    except Exception:  # noqa: BLE001 - copy fallback only
        pass
    model_id = str((generation.parameters or {}).get("_model_id") or "")
    if model_id == "kling-4.0":
        reason = kling4_public_failure_message(generation.error) or (
            "Сервис генерации завершил задачу с ошибкой."
        )
    else:
        reason = _friendly_generation_error(generation.error)
    return (
        "❌ Генерация не выполнена\n\n"
        f"{_generation_model_title(generation)}\n"
        f"{reason}"
        f"{refund}\n\nUUID задачи: {generation.id}"
    )


async def _generation_for_notification(
    session: AsyncSession,
    notification: Notification,
) -> Generation | None:
    if notification.kind not in _GENERATION_NOTIFICATION_KINDS:
        return None
    # New rows carry an explicit generation FK. Keep a fallback for legacy rows
    # created before that column existed, where Notification.id == Generation.id.
    generation_id = notification.generation_id or notification.id
    generation = await session.get(Generation, generation_id)
    if generation is None or generation.user_id != notification.user_id:
        return None
    return generation


def _sync_generation_delivery(generation: Generation | None, delivery: NotificationDelivery) -> None:
    if generation is None:
        return
    generation.telegram_notification_status = delivery.status
    if delivery.status == "sent":
        generation.telegram_notification_sent_at = delivery.sent_at
        generation.telegram_message_id = delivery.external_message_id


async def _send_generation_success(  # type: ignore[no-untyped-def]
    bot: Bot,
    *,
    session: AsyncSession,
    chat_id: int,
    generation: Generation,
    action_context_ids: dict[str, uuid.UUID] | None = None,
):
    urls = _generation_result_urls(generation)
    result_url = urls[0] if urls else None
    text = _generation_success_text(generation, result_count=max(1, len(urls)))
    keyboard = _generation_keyboard(generation, result_url, action_context_ids)
    if not result_url:
        return await bot.send_message(chat_id=chat_id, text=text, reply_markup=keyboard)

    media_type = _generation_media_type(generation)
    if media_type == "image" and len(urls) > 1:
        album_message = await send_generation_result_image_album(
            bot,
            chat_id=chat_id,
            generation=generation,
            result_urls=urls,
            caption=text,
        )
        if album_message is not None:
            if keyboard is not None:
                try:
                    await bot.send_message(
                        chat_id=chat_id,
                        text="Действия с результатом",
                        reply_markup=keyboard,
                    )
                except TelegramAPIError as exc:
                    logger.info(
                        "generation_notification_album_actions_failed",
                        extra={
                            "generation_id": str(generation.id),
                            "error_type": type(exc).__name__,
                        },
                    )
            return album_message

    return await send_generation_result_media(
        bot,
        session=session,
        chat_id=chat_id,
        generation=generation,
        media_type=media_type,
        result_url=result_url,
        caption=text,
        reply_markup=keyboard,
    )


async def _send_generation_notification(  # type: ignore[no-untyped-def]
    bot: Bot,
    *,
    session: AsyncSession,
    chat_id: int,
    notification: Notification,
    generation: Generation,
    action_context_ids: dict[str, uuid.UUID] | None = None,
):
    if notification.kind == "generation_succeeded" and generation.status == "succeeded":
        return await _send_generation_success(
            bot,
            session=session,
            chat_id=chat_id,
            generation=generation,
            action_context_ids=action_context_ids,
        )
    if notification.kind == "generation_failed" and generation.status == "failed":
        return await bot.send_message(
            chat_id=chat_id,
            text=_generation_failure_text(generation),
            reply_markup=_generation_keyboard(generation),
        )
    return await bot.send_message(chat_id=chat_id, text=_notification_text(notification))


async def _process_delivery(bot: Bot, delivery_id: uuid.UUID) -> None:
    async with SessionFactory() as session:
        delivery = await session.get(NotificationDelivery, delivery_id, with_for_update=True)
        if delivery is None or delivery.status != "sending":
            return
        notification = await session.get(Notification, delivery.notification_id)
        if notification is None:
            await NotificationDeliveryService.mark_terminal(
                session,
                delivery,
                status="failed",
                error="notification_missing",
            )
            await session.commit()
            return

        generation = await _generation_for_notification(session, notification)
        if generation is not None and (
            generation.telegram_notification_sent_at is not None
            or generation.telegram_notification_status == "sent"
        ):
            # Normal duplicate callbacks/outbox re-enqueues are suppressed at the
            # generation row in addition to the unique notification delivery row.
            await NotificationDeliveryService.mark_sent(
                session,
                delivery,
                external_message_id=generation.telegram_message_id,
            )
            generation.telegram_notification_status = "sent"
            await session.commit()
            return

        if generation is not None:
            generation.telegram_notification_status = "sending"

        user = await session.get(User, notification.user_id)
        if user is None or not user.is_active:
            await NotificationDeliveryService.mark_terminal(
                session,
                delivery,
                status="undeliverable",
                error="user_inactive_or_missing",
            )
            _sync_generation_delivery(generation, delivery)
            await session.commit()
            return
        if user.telegram_id is None:
            await NotificationDeliveryService.mark_terminal(
                session, delivery, status="suppressed", error="telegram_not_connected",
            )
            _sync_generation_delivery(generation, delivery)
            await session.commit()
            return
        if notification.kind == SUPPORT_INCOMING_KIND:
            if not await SupportConversationService.authorized_operator(session, user.id, lock=True):
                await NotificationDeliveryService.mark_terminal(
                    session, delivery, status="suppressed",
                    error="support_operator_authorization_revoked",
                )
                await session.commit()
                return
        if notification.kind in {"neironych_balance_low", "neironych_balance_recovered"}:
            await NeironychBalanceAlertService.acquire_lock(session)
            if not await NeironychBalanceAlertService.authorized_owner(session, user.id, lock=True):
                await NotificationDeliveryService.mark_terminal(
                    session,
                    delivery,
                    status="suppressed",
                    error="owner_authorization_revoked",
                )
                await session.commit()
                return
            # Hold the same transaction advisory lock used by polling through
            # Telegram send + delivery commit. A newer balance transition cannot
            # commit after this freshness check but before the older message sends.
            if not await NeironychBalanceAlertService.is_current_notice(session, notification):
                await NotificationDeliveryService.mark_terminal(
                    session,
                    delivery,
                    status="suppressed",
                    error="balance_episode_superseded",
                )
                await session.commit()
                return
        preference = await session.get(UserPreference, user.id)
        if (
            preference is not None
            and not preference.notifications_enabled
            and notification.kind not in _ADMIN_OPERATIONAL_NOTIFICATION_KINDS
        ):
            await NotificationDeliveryService.mark_terminal(
                session,
                delivery,
                status="suppressed",
                error="notifications_disabled",
            )
            _sync_generation_delivery(generation, delivery)
            await session.commit()
            return
        if (
            delivery.purpose == "marketing"
            and preference is not None
            and not preference.marketing_notifications
        ):
            await NotificationDeliveryService.mark_terminal(
                session,
                delivery,
                status="suppressed",
                error="marketing_notifications_disabled",
            )
            _sync_generation_delivery(generation, delivery)
            await session.commit()
            return

        try:
            if notification.kind == GENERATION_PROGRESS_KIND:
                await deliver_generation_progress(
                    bot, session=session, notification=notification,
                    delivery=delivery, chat_id=user.telegram_id,
                )
                await session.commit()
                return
            action_context_ids: dict[str, uuid.UUID] = {}
            if generation is not None:
                action_context_ids = await _ensure_action_contexts(session, generation)
            if generation is not None:
                message = await _send_generation_notification(
                    bot,
                    session=session,
                    chat_id=user.telegram_id,
                    notification=notification,
                    generation=generation,
                    action_context_ids=action_context_ids,
                )
            elif notification.kind in _PROMPT_TOOL_NOTIFICATION_KINDS:
                message = await bot.send_message(
                    chat_id=user.telegram_id,
                    text=_prompt_tool_notification_text(notification),
                    parse_mode="HTML",
                )
            elif notification.kind in _ADMIN_OPERATIONAL_NOTIFICATION_KINDS:
                message = await bot.send_message(
                    chat_id=user.telegram_id,
                    text=_notification_text(notification),
                    reply_markup=(
                        _support_admin_keyboard(notification)
                        if notification.kind == SUPPORT_INCOMING_KIND
                        else _creator_partnership_admin_keyboard(notification)
                    ),
                )
            else:
                message = await bot.send_message(
                    chat_id=user.telegram_id,
                    text=_notification_text(notification),
                )
        except GenerationMediaPending as exc:
            await NotificationDeliveryService.defer_without_attempt(
                session,
                delivery,
                error=f"generation_media_pending:{exc}",
                retry_after_seconds=settings.notification_media_pending_retry_seconds,
            )
            _sync_generation_delivery(generation, delivery)
        except TelegramForbiddenError as exc:
            await NotificationDeliveryService.mark_terminal(
                session,
                delivery,
                status="undeliverable",
                error=f"telegram_forbidden:{exc}",
            )
            _sync_generation_delivery(generation, delivery)
        except TelegramRetryAfter as exc:
            if notification.kind == GENERATION_PROGRESS_KIND:
                await NotificationDeliveryService.defer_without_attempt(
                    session, delivery, error="telegram_progress_retry_after",
                    retry_after_seconds=int(exc.retry_after),
                )
            else:
                await NotificationDeliveryService.mark_retry(
                    session,
                    delivery,
                    error=f"telegram_retry_after:{exc}",
                    retry_after_seconds=int(exc.retry_after),
                )
            _sync_generation_delivery(generation, delivery)
        except TelegramBadRequest as exc:
            if _is_unreachable_chat_error(exc):
                await NotificationDeliveryService.mark_terminal(
                    session,
                    delivery,
                    status="undeliverable",
                    error=f"telegram_unreachable:{exc}",
                )
            else:
                await NotificationDeliveryService.mark_retry(
                    session,
                    delivery,
                    error=f"telegram_bad_request:{exc}",
                )
            _sync_generation_delivery(generation, delivery)
        except TelegramAPIError as exc:
            await NotificationDeliveryService.mark_retry(
                session,
                delivery,
                error=f"telegram_api:{exc}",
            )
            _sync_generation_delivery(generation, delivery)
        except Exception as exc:  # noqa: BLE001 - worker must persist retry state before continuing
            logger.exception("notification_delivery_unexpected_error", extra={"delivery_id": str(delivery.id)})
            await NotificationDeliveryService.mark_retry(
                session,
                delivery,
                error=f"unexpected:{type(exc).__name__}:{exc}",
            )
            _sync_generation_delivery(generation, delivery)
        else:
            await NotificationDeliveryService.mark_sent(
                session,
                delivery,
                external_message_id=str(message.message_id),
            )
            _sync_generation_delivery(generation, delivery)
        await session.commit()


async def run() -> None:
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is required for the notification worker")
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    bot = Bot(settings.bot_token)
    next_balance_poll = 0.0
    try:
        while True:
            await _heartbeat(redis)
            if time.monotonic() >= next_balance_poll:
                next_balance_poll = time.monotonic() + settings.neironych_balance_alert_poll_seconds
                poll_started = time.monotonic()
                poll_token = request_id_var.set(f"neironych-balance:{uuid.uuid4()}")
                try:
                    async with asyncio.timeout(_BALANCE_POLL_TIMEOUT_SECONDS):
                        queued = await NeironychBalanceAlertService.poll_once()
                    logger.info(
                        "neironych_balance_poll_completed queued=%s",
                        queued,
                        extra={"duration_ms": round((time.monotonic() - poll_started) * 1000, 3)},
                    )
                except TimeoutError:
                    logger.warning(
                        "neironych_balance_poll_failed category=deadline",
                        extra={"duration_ms": round((time.monotonic() - poll_started) * 1000, 3)},
                    )
                except httpx.HTTPStatusError as exc:
                    status_code = exc.response.status_code
                    category = (
                        "auth" if status_code in {401, 403}
                        else "endpoint_missing" if status_code == 404
                        else "rate_limited" if status_code == 429
                        else "upstream_error" if status_code >= 500
                        else "http_client_error"
                    )
                    logger.warning(
                        "neironych_balance_poll_failed category=%s status_code=%s",
                        category, status_code,
                        extra={"duration_ms": round((time.monotonic() - poll_started) * 1000, 3)},
                    )
                except httpx.TimeoutException:
                    logger.warning(
                        "neironych_balance_poll_failed category=timeout",
                        extra={"duration_ms": round((time.monotonic() - poll_started) * 1000, 3)},
                    )
                except httpx.TransportError:
                    logger.warning(
                        "neironych_balance_poll_failed category=transport",
                        extra={"duration_ms": round((time.monotonic() - poll_started) * 1000, 3)},
                    )
                except Exception as exc:  # noqa: BLE001 - monitoring cannot interrupt customer delivery
                    logger.warning(
                        "neironych_balance_poll_failed category=invalid_or_internal error_type=%s",
                        type(exc).__name__,
                        extra={"duration_ms": round((time.monotonic() - poll_started) * 1000, 3)},
                    )
                finally:
                    request_id_var.reset(poll_token)
            async with SessionFactory() as session:
                claimed = await NotificationDeliveryService.claim_batch(session)
                delivery_ids = [row.id for row in claimed]
                await session.commit()
            if not delivery_ids:
                await asyncio.sleep(settings.notification_worker_poll_seconds)
                continue
            for delivery_id in delivery_ids:
                await _process_delivery(bot, delivery_id)
                await _heartbeat(redis)
    finally:
        await redis.aclose()
        await bot.session.close()


def main() -> None:
    configure_logging()
    asyncio.run(run())


if __name__ == "__main__":
    main()
