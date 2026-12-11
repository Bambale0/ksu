"""Native HappyWan contract for server-resolved Neironych inputs."""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import urlsplit

HAPPYWAN_MODEL = "happywan"
_REFERENCES = {
    "Image": ("image_urls", "reference_images", 50),
    "Video": ("video_urls", "reference_videos", 10),
    "Audio": ("audio_urls", "reference_audios", 10),
}
_CONTROLS = {
    "model", "scenario", "prompt", "resolution", "duration", "aspect_ratio",
    "generate_audio", "n",
} | {key for local, wire, _ in _REFERENCES.values() for key in (local, wire)}
_TOKEN = re.compile(r"(?<![\w@])@?(Image|Video|Audio)[ _]?([0-9]+)(?!\w)", re.I)


def _reference_url(item: Any) -> str:
    if isinstance(item, dict) and set(item) == {"url"}:
        item = item["url"]
    if not isinstance(item, str) or not item or any(char.isspace() for char in item):
        raise ValueError("HappyWan references require an HTTPS URL")
    parsed = urlsplit(item)
    if parsed.scheme != "https" or not parsed.hostname or "@" in parsed.netloc or parsed.fragment:
        raise ValueError("HappyWan references require an HTTPS URL")
    return item


def build_happywan_payload(recipe: dict[str, Any]) -> dict[str, Any]:
    """Compile text, ordered references or video edit to the reviewed native API."""
    if recipe.keys() - _CONTROLS or recipe.get("model", HAPPYWAN_MODEL) != HAPPYWAN_MODEL:
        raise ValueError("Unsupported HappyWan control or model")
    prompt = recipe.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20_000:
        raise ValueError("HappyWan requires a prompt of up to 20000 characters")

    resolution = recipe.get("resolution", "720p")
    if not isinstance(resolution, str) or resolution.lower() not in ("480p", "720p", "1080p"):
        raise ValueError("Unsupported HappyWan resolution")
    audio = recipe.get("generate_audio", True)
    count = recipe.get("n", 1)
    if not isinstance(audio, bool) or type(count) is not int or count != 1:
        raise ValueError("HappyWan requires a boolean audio setting and one output")

    payload: dict[str, Any] = {
        "model": HAPPYWAN_MODEL, "resolution": resolution.lower(), "generate_audio": audio, "n": 1,
    }
    counts = {}
    for kind, (local, wire, maximum) in _REFERENCES.items():
        if local in recipe and wire in recipe:
            raise ValueError(f"Specify one {kind} reference list")
        refs = recipe.get(wire, recipe.get(local, []))
        if not isinstance(refs, (list, tuple)) or len(refs) > maximum:
            raise ValueError(f"HappyWan allows up to {maximum} {kind.lower()} references")
        counts[kind] = len(refs)
        if refs:
            # Do not deduplicate. Index positions are part of the prompt contract.
            payload[wire] = [{"url": _reference_url(item)} for item in refs]

    def normalize_token(match: re.Match[str]) -> str:
        kind = match[1].title()
        digits = match[2]
        if len(digits) > 2 or not 1 <= int(digits) <= counts[kind]:
            raise ValueError(f"HappyWan prompt refers to a missing {kind.lower()} slot")
        return f"@{kind} {int(digits)}"

    prompt = _TOKEN.sub(normalize_token, prompt)
    if len(prompt) > 20_000:
        raise ValueError("HappyWan prompt exceeds 20000 characters after token expansion")
    payload["prompt"] = prompt

    has_refs = any(counts.values())
    scenario = recipe.get("scenario", "reference" if has_refs else "text")
    if scenario == "edit":
        if not counts["Video"] or "duration" in recipe or "aspect_ratio" in recipe:
            raise ValueError("HappyWan edit needs a source video and inherits duration and aspect ratio")
        payload["omni_reference_task_type"] = "edit"
    else:
        if scenario != ("reference" if has_refs else "text"):
            raise ValueError("Unsupported HappyWan scenario or incompatible references")
        duration = recipe.get("duration", 5)
        if type(duration) is not int or not 2 <= duration <= 45:
            raise ValueError("HappyWan duration must be an integer from 2 to 45 seconds")
        ratio = recipe.get("aspect_ratio", "adaptive")
        if ratio not in ("adaptive", "1:1", "16:9", "9:16", "4:3", "3:4", "21:9"):
            raise ValueError("Unsupported HappyWan aspect ratio")
        payload.update(duration=duration, aspect_ratio=ratio)

    if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()) >= 1024 * 1024:
        raise ValueError("HappyWan request exceeds the provider body limit")
    return payload


def prepare_happywan_product_recipe(
    recipe: dict[str, Any], *, resolve_url: Callable[[str], str],
) -> dict[str, Any]:
    """Translate ROXY's ordered media slots at the provider boundary.

    The caller resolves only authorized product/workflow media. Do not merge
    competing aliases or deduplicate identical URLs: prompt indices are stable.
    """
    result = dict(recipe)
    for kind, (local, wire, maximum) in _REFERENCES.items():
        canonical = f"reference_{kind.lower()}_urls"
        aliases = [field for field in (canonical, local, wire) if field in result]
        if len(aliases) > 1:
            raise ValueError(f"Specify one {kind} reference list")
        if not aliases:
            continue
        values = result.pop(aliases[0])
        if not isinstance(values, (list, tuple)) or len(values) > maximum:
            raise ValueError(f"HappyWan allows up to {maximum} {kind.lower()} references")
        resolved: list[str] = []
        for value in values:
            if isinstance(value, dict) and set(value) == {"url"}:
                value = value["url"]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Invalid HappyWan {kind.lower()} reference")
            resolved.append(_reference_url(resolve_url(value)))
        result[local] = resolved
    if result.get("scenario") == "references":
        result["scenario"] = "reference"
    return result


def calculate_happywan_charge(
    *, output_duration_ms: int, reference_video_durations_ms: list[int],
    unit_price_rox: Decimal,
) -> tuple[Decimal, Decimal]:
    """Price measured output and video reference durations at one retail rate.

    Callers must supply server-verified metadata, not client billing_seconds.
    The edit caller must resolve the inherited output duration independently.
    Keep milliseconds until the final wallet rounding; count repeated slots.
    """
    if not isinstance(reference_video_durations_ms, list) or len(reference_video_durations_ms) > 10:
        raise ValueError("HappyWan accepts at most ten video reference durations")
    durations = [output_duration_ms, *reference_video_durations_ms]
    if any(type(value) is not int or value <= 0 for value in durations):
        raise ValueError("HappyWan requires positive verified media durations")
    if not isinstance(unit_price_rox, Decimal) or not unit_price_rox.is_finite() or unit_price_rox <= 0:
        raise ValueError("HappyWan requires an explicit positive retail tariff")
    seconds = Decimal(sum(durations)) / Decimal(1000)
    cost = (seconds * unit_price_rox).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if cost <= 0:
        raise ValueError("HappyWan charge must be positive")
    return seconds, cost


def happywan_reference_requirements(prompt: str) -> dict[str, int]:
    counts = {"image": 0, "video": 0, "audio": 0}
    for match in _TOKEN.finditer(prompt):
        key = match[1].lower()
        digits = match[2]
        if len(digits) > 2:
            raise ValueError("Некорректный номер референса HappyWan")
        counts[key] = max(counts[key], int(digits))
    return counts
