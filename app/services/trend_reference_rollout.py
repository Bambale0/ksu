"""Read-only proposals for opting legacy trend recipes into named references."""
from __future__ import annotations

from typing import Any

from app.services.trend_references import extract_reference_slots
from app.services.trends import TrendService


def propose_named_references(
    title: str, payload: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """Never infer semantic roles or change the effective legacy recipe.

    A proposal needs explicit operator review. No database or provider calls.
    """
    if str(payload.get("schema_version", 1) or 1) != "1":
        return "workflow", None
    if payload.get("reference_schema") is not None:
        return "already_named", None
    try:
        legacy = TrendService.normalize_recipe(title, payload)
        discovered = extract_reference_slots(legacy["prompt"])
    except (ValueError, KeyError, TypeError):
        return "invalid_legacy", None
    if not discovered:
        return "no_numbered_references", None

    minimum = legacy["min_references"]
    maximum = legacy["max_references"]
    video_count = legacy["video_reference_count"]
    if legacy["template_video_url"]:
        return "review_pinned_video", None
    needed_images = sum(slot["kind"] == "image" for slot in discovered)
    needed_videos = sum(slot["kind"] == "video" for slot in discovered)
    if needed_images > maximum or needed_videos != video_count:
        return "review_reference_count", None
    if needed_images > minimum:
        return "review_required_count", None
    if not 1 <= maximum + video_count <= 16:
        return "review_capacity", None

    slots = [
        {
            "id": f"{kind}_{index}",
            "label": f"{'Фото' if kind == 'image' else 'Видео'} {index}",
            "description": "",
            "kind": kind,
            "source": "user",
            "required": kind == "video" or index <= minimum,
            "order": offset + index - 1,
        }
        for kind, count, offset in (("image", maximum, 0), ("video", video_count, maximum))
        for index in range(1, count + 1)
    ]
    schema = {"mode": "strict" if minimum == maximum else "range", "slots": slots}
    try:
        named = TrendService.normalize_recipe(title, {**payload, "reference_schema": schema})
    except (ValueError, KeyError, TypeError):
        return "review_validation", None
    normalized_schema = named.pop("reference_schema", None)
    if normalized_schema is None or named != legacy:
        return "review_contract_change", None

    # Compare the real provider parameter mapping at both admissible boundaries.
    # This is deliberately local, not a request to the provider.
    try:
        for count in {minimum, maximum}:
            refs = TrendService._validation_reference_urls(count)
            before = TrendService._parameters_with_references(legacy, refs, template=True)
            after = TrendService._parameters_with_references(
                {**named, "reference_schema": normalized_schema}, refs, template=True,
            )
            if before != after:
                return "review_contract_change", None
    except (ValueError, KeyError, TypeError):
        return "review_validation", None
    return "candidate", normalized_schema
