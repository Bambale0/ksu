"""HappyWan retail admission; native wire normalization remains separate."""
from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select

from app.core.config import settings
from app.db.reference_models import UserReference
from app.services.happywan_contract import (
    build_happywan_payload, calculate_happywan_charge, prepare_happywan_product_recipe,
)

RESOLUTIONS = ("480p", "720p", "1080p")
REFERENCE_FIELDS = {
    "image": ("reference_image_urls", "image_urls", "reference_images", "image_url", "input_urls", "image_input"),
    "video": ("reference_video_urls", "video_urls", "reference_videos", "video_url"),
    "audio": ("reference_audio_urls", "audio_urls", "reference_audios", "audio_url"),
}


def retail_rates() -> dict[str, Decimal]:
    from app.services.model_catalog import ModelCatalog

    config = ModelCatalog._pricing_overrides().get("happywan")
    tiers = config.get("by_resolution") if isinstance(config, dict) else None
    if not isinstance(tiers, dict) or set(tiers) != set(RESOLUTIONS):
        raise ValueError("Настройте тариф HappyWan для 480p, 720p и 1080p")
    try:
        base = Decimal(str(config["per_second"]))
        rates = {name: Decimal(str(value)) for name, value in tiers.items()}
    except (InvalidOperation, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Некорректный тариф HappyWan") from exc
    if any(not rate.is_finite() or rate <= 0 for rate in [base, *rates.values()]):
        raise ValueError("Тариф HappyWan должен быть положительным")
    return rates


def available() -> bool:
    override = settings.happywan_enabled
    enabled = settings.is_production if override is None else override
    if not enabled or not settings.neironych_api_key:
        return False
    try:
        retail_rates()
    except ValueError:
        return False
    return True


def canonical_parameters(parameters: dict[str, Any], *, input_url: str | None = None) -> dict[str, Any]:
    result = dict(parameters)
    for kind, fields in REFERENCE_FIELDS.items():
        canonical = fields[0]
        present = [name for name in fields if name in result]
        if len(present) > 1:
            raise ValueError(f"Используйте один список {kind}-референсов")
        if present:
            key = present[0]
            values = result.pop(key)
            if key.endswith("_url") and isinstance(values, str):
                values = [values]
            if not isinstance(values, list):
                raise ValueError("Референсы должны быть списком")
            urls = []
            for value in values:
                if isinstance(value, dict) and set(value) == {"url"}:
                    value = value["url"]
                if not isinstance(value, str) or not value:
                    raise ValueError("Некорректная ссылка на референс")
                urls.append(value)
            if urls:
                result[canonical] = urls
    if input_url:
        current = result.get("reference_image_urls")
        if current and input_url not in current:
            raise ValueError("Не смешивайте отдельное фото и список референсов")
        if not current:
            result["reference_image_urls"] = [input_url]
    if result.get("scenario") in (None, "", "generate", "references"):
        result.pop("scenario", None)
    if result.get("scenario") not in (None, "text", "reference", "edit"):
        raise ValueError("Неизвестный режим HappyWan")
    if result.get("scenario") != "edit":
        result["scenario"] = "reference" if any(result.get(names[0]) for names in REFERENCE_FIELDS.values()) else "text"
    return result


def _wire_url(value: str) -> str:
    from app.services.neironych_generation_provider import NeironychGenerationProviderService

    return NeironychGenerationProviderService._public_reference_url(value)


def validated_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    clean = canonical_parameters(parameters)
    if clean.get("scenario") == "edit" and len(clean.get("reference_video_urls", [])) != 1:
        raise ValueError("Для редактирования загрузите одно исходное видео")
    payload = build_happywan_payload(prepare_happywan_product_recipe(clean, resolve_url=_wire_url))
    clean["prompt"] = payload["prompt"]
    clean["resolution"] = payload["resolution"]
    clean["generate_audio"] = payload["generate_audio"]
    if "duration" in payload:
        clean["duration"] = payload["duration"]
        clean["aspect_ratio"] = payload["aspect_ratio"]
    return clean


async def measured_video_ms(session: Any, url: str) -> int:
    from app.services.template_video import TemplateVideoService

    owner = session.info.get("current_user_id")
    row = None
    if session.info.get("authorized_template_video_url") == url:
        row = await TemplateVideoService.authorized_reference(session, url)
    elif owner is not None:
        row = await session.scalar(select(UserReference).where(
            UserReference.user_id == owner,
            UserReference.source_url == url,
            UserReference.kind == "video",
            UserReference.status == "ready",
            UserReference.probe_status == "ready",
        ).limit(1))
    duration = getattr(row, "duration_ms", None)
    if getattr(row, "probe_status", None) != "ready" or type(duration) is not int or duration <= 0:
        raise ValueError("Загрузите и проверьте своё видео перед расчётом стоимости")
    if getattr(row, "kind", None) == "video" and not getattr(row, "video_codec", None):
        raise ValueError("Загрузите видео с видеодорожкой")
    return duration


async def prepare(session: Any, parameters: dict[str, Any], *,
                  future_reference_fields: tuple[str, ...] = ()):
    from app.services.model_catalog import ModelCatalog, InvalidModelParametersError

    if not available():
        raise InvalidModelParametersError("HappyWan пока недоступен")
    clean = validated_parameters(parameters)
    rate = retail_rates()[clean["resolution"]]
    measured: dict[str, int] = {}
    refs = clean.get("reference_video_urls", [])
    future = "reference_video_urls" in future_reference_fields
    if future and clean.get("scenario") == "edit":
        # The source does not exist until the customer uploads it. A zero
        # estimate is only a catalog placeholder, never a generation quote.
        return ModelCatalog.get("happywan"), clean, Decimal("0"), None, rate
    if not future:
        for url in refs:
            if url not in measured:
                measured[url] = await measured_video_ms(session, url)
    durations = [measured[url] for url in refs] if not future else []
    if any(not 2_000 <= duration <= 45_000 for duration in durations):
        raise ValueError("Длительность каждого видеореференса HappyWan должна быть от 2 до 45 секунд")
    if sum(durations) > 45_000:
        raise ValueError("Общая длительность видеореференсов HappyWan не должна превышать 45 секунд")
    output_ms = durations[0] if clean.get("scenario") == "edit" else clean["duration"] * 1000
    seconds, cost = calculate_happywan_charge(output_duration_ms=output_ms,
        reference_video_durations_ms=durations, unit_price_rox=rate)
    # Legacy clients and preset rows use integer billing_seconds. Charge is
    # calculated from exact milliseconds, not this rounded display summary.
    return ModelCatalog.get("happywan"), clean, cost, math.ceil(seconds), rate
