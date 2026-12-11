from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Generation
from app.db.admin_models import AdminRuntimeSetting

_PROVIDER_ROUTES: dict[str, tuple[str, ...]] = {
    "nano-banana": ("nexus", "kie"),
    "nano-banana-edit": ("nexus", "kie"),
    "nano-banana-pro": ("nexus", "neironych", "kie"),
    "nano-banana-2": ("nexus", "neironych", "kie"),
    "nano-banana-2-lite": ("nexus", "neironych", "kie"),
    "gpt-image-2-t2i": ("nexus", "neironych", "kie"),
    "gpt-image-2-i2i": ("nexus", "neironych", "kie"),
    "grok-video-1.5": ("kie", "neironych"),
    "grok-video-t2v": ("neironych", "kie"),
    "grok-video-i2v": ("neironych", "kie"),
    "seedream-5-lite-t2i": ("nexus", "kie"),
    "seedream-5-lite-i2i": ("nexus", "kie"),
    "seedream-5-pro-t2i": ("nexus", "kie"),
    "seedream-5-pro-i2i": ("nexus", "kie"),
    "seedance-2.0": ("nexus", "neironych", "kie"),
    "seedance-2.0-fast": ("nexus", "kie"),
    "seedance-2.0-mini": ("nexus", "kie"),
    "seedance-2.5": ("nexus", "neironych", "kie"),
    "happywan": ("neironych",),
    "wan-2.7-t2v": ("nexus", "kie"),
    "wan-2.7-i2v": ("nexus", "kie"),
    "kling-3.0": ("nexus", "kie"),
    "kling-4.0": ("kie",),
    "kling-motion-2.6": ("nexus", "kie"),
    "veo-3.1": ("nexus", "kie"),
    "gemini-omni-video": ("nexus", "kie"),
}

ROUTES_SETTING_KEY = "generation_provider_routes"


def route_options() -> dict[str, list[list[str]]]:
    options: dict[str, list[list[str]]] = {}
    for model, route in _PROVIDER_ROUTES.items():
        choices: list[list[str]] = [list(route)]
        if model == "kling-4.0":
            choices.extend([["neironych", "kie"], ["kie", "neironych"], ["neironych"]])
        if model in {"seedream-5-pro-t2i", "seedream-5-pro-i2i"}:
            choices.extend([
                ["kie", "nexus"], ["neironych", "kie", "nexus"],
                ["neironych", "nexus", "kie"], ["neironych", "kie"],
                ["neironych", "nexus"], ["neironych"],
            ])
        if model in {"grok-video-1.5", "grok-video-t2v", "grok-video-i2v"}:
            choices.append(list(reversed(route)))
        for provider in route:
            choice = [provider]
            if choice not in choices:
                choices.append(choice)
        if len(route) > 2:
            for start in range(len(route)):
                choice = list(route[start:])
                if len(choice) > 1 and choice not in choices:
                    choices.append(choice)
            for fallback in route[1:]:
                choice = [route[0], fallback]
                if choice not in choices:
                    choices.append(choice)
        for choice in list(choices):
            if "neironych" in choice:
                primary = ["neironych", *(provider for provider in choice if provider != "neironych")]
                if primary not in choices:
                    choices.append(primary)
        options[model] = choices
    return options


def validate_routes(routes: dict[str, Any]) -> dict[str, list[str]]:
    if set(routes) != set(_PROVIDER_ROUTES):
        raise ValueError("Specify routes for every managed generation model")
    validated: dict[str, list[str]] = {}
    for model in _PROVIDER_ROUTES:
        route = routes[model]
        allowed = route_options()[model]
        if route not in allowed:
            raise ValueError(f"Unsupported provider route for {model}")
        validated[model] = list(route)
    return validated


def validate_user_routes(value: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
    if not isinstance(value, dict):
        raise ValueError("User provider routes must be an object")
    options = route_options()
    validated: dict[str, dict[str, list[str]]] = {}
    for user_id, routes in value.items():
        try:
            key = str(uuid.UUID(str(user_id)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("User provider routes require internal user UUIDs") from exc
        if key in validated:
            raise ValueError("Duplicate user provider route scope")
        if not isinstance(routes, dict):
            raise ValueError("Each user provider route scope must be an object")
        scoped: dict[str, list[str]] = {}
        for model, route in routes.items():
            if model not in options or route not in options[model]:
                raise ValueError(f"Unsupported user provider route for {model}")
            scoped[model] = list(route)
        validated[key] = scoped
    return validated


async def configured_routes(session: AsyncSession) -> dict[str, Any]:
    row = await session.get(AdminRuntimeSetting, ROUTES_SETTING_KEY, populate_existing=True)
    defaults = {k: list(v) for k, v in _PROVIDER_ROUTES.items()}
    if row is None:
        return {"revision": 1, "routes": defaults, "user_routes": {}}
    value = row.value if isinstance(row.value, dict) else {}
    scopes = validate_user_routes(value.get("user_routes", {}))
    stored_routes = row.value.get("routes") if isinstance(row.value, dict) else None
    # Preserve the original three-model migration, but merge subsequent
    # registry additions without resetting deliberate admin provider choices.
    legacy = {"seedance-2.0", "seedance-2.5", "nano-banana-pro"}
    if not isinstance(stored_routes, dict) or set(stored_routes) == legacy:
        return {"revision": int(value.get("revision", 1)), "routes": defaults,
                "user_routes": scopes}
    if set(stored_routes) - set(_PROVIDER_ROUTES):
        raise ValueError("Unknown managed generation model in stored routes")
    merged = defaults | stored_routes
    if set(stored_routes) - {"kling-4.0", "happywan"} == set(_PROVIDER_ROUTES) - {
        "grok-video-1.5", "grok-video-t2v", "grok-video-i2v", "kling-4.0", "happywan",
    }:
        # This feature explicitly expands these four historical defaults. Keep
        # other admin choices (e.g. Kie-primary Seedream) and frozen jobs intact.
        # After the expanded registry is saved, [nexus,kie] remains an opt-out.
        for model in ("nano-banana-2", "nano-banana-2-lite", "gpt-image-2-t2i", "gpt-image-2-i2i"):
            if stored_routes[model] == ["nexus", "kie"]:
                merged[model] = defaults[model]
    return {"revision": int(row.value["revision"]), "routes": validate_routes(merged),
            "user_routes": scopes}


async def configured_route(
    session: AsyncSession, model: str, *, user_id: uuid.UUID | None = None,
) -> tuple[tuple[str, ...] | None, int]:
    if model not in _PROVIDER_ROUTES:
        return None, 0
    config = await configured_routes(session)
    scoped = config["user_routes"].get(str(user_id), {}) if user_id is not None else {}
    return tuple(scoped.get(model, config["routes"][model])), config["revision"]


def select_kling4_route(
    model_id: str,
    parameters: dict[str, Any],
    route: tuple[str, ...] | None,
) -> tuple[tuple[str, ...] | None, str | None]:
    """Preselect the only supplier that can preserve a Kling 4 request.

    This is a request-local route snapshot, not an admin configuration change.
    Incompatible provider attempts must be filtered before a debit/outbox.
    """
    if model_id != "kling-4.0" or not route:
        return route, None
    reason: str | None = None
    if parameters.get("elements"):
        reason = "elements"
    elif parameters.get("voices"):
        reason = "voices"
    elif parameters.get("keep_original_sound") is True and parameters.get("video_urls"):
        reason = "original_sound"
    elif parameters.get("aspect_ratio") == "auto" and not any(
        parameters.get(field) for field in ("image_urls", "video_urls", "elements", "voices")
    ):
        reason = "automatic_geometry"
    if reason is None:
        return route, None
    if "kie" not in route:
        raise ValueError(
            "Сейчас нельзя создать видео с выбранными настройками. "
            "Попробуйте изменить параметры или повторите позднее."
        )
    return ("kie",), reason


def route_for_model(model_id: str) -> tuple[str, ...] | None:
    return _PROVIDER_ROUTES.get(str(model_id or "").strip().lower())


def route_snapshot(parameters: dict[str, Any] | None) -> tuple[str, ...]:
    raw = (parameters or {}).get("_provider_route")
    if not isinstance(raw, list):
        return ()
    return tuple(str(item).strip().lower() for item in raw if str(item).strip())


def route_index(generation: Generation) -> int:
    params = generation.parameters or {}
    try:
        value = int(params.get("_provider_route_index") or 0)
    except (TypeError, ValueError):
        value = 0
    return max(0, value)


def idempotency_key(generation: Generation) -> str:
    return f"generation:{generation.id}:provider:{route_index(generation)}"


async def switch_to_fallback(
    session: AsyncSession,
    generation_id: uuid.UUID,
    *,
    reason: str,
    expected_provider: str | None = None,
    terminal_failure: bool = False,
) -> Generation | None:
    generation = await session.scalar(
        select(Generation).where(Generation.id == generation_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if generation is None or generation.status in {"succeeded", "failed"}:
        return None

    if expected_provider is not None and generation.provider != expected_provider:
        return None
    if not terminal_failure and (
        generation.external_id or (generation.parameters or {}).get("_submission_uncertain")
    ):
        return None

    route = route_snapshot(generation.parameters)
    if not route:
        return None

    current_provider = str(generation.provider or "").strip().lower()
    index = route_index(generation)
    if index >= len(route) or route[index] != current_provider:
        try:
            index = route.index(current_provider)
        except ValueError:
            return None

    next_index = index + 1
    if next_index >= len(route):
        return None

    params = dict(generation.parameters or {})
    history = list(params.get("_provider_attempts") or [])
    history.append(
        {
            "ordinal": index,
            "provider": current_provider,
            "outcome": "fallback",
            "reason": str(reason or "")[:500],
            "external_id": generation.external_id,
            "idempotency_key": idempotency_key(generation),
            "at": datetime.now(UTC).isoformat(),
        }
    )
    params["_provider_attempts"] = history[-8:]
    params["_provider_route_index"] = next_index
    params.pop("_neironych_submission", None)
    params.pop("_submission_uncertain", None)
    params.pop("_submission_uncertain_at", None)
    params.pop("_provider_submitted_at", None)

    generation.parameters = params
    generation.provider = route[next_index]
    generation.external_id = None
    generation.status = "retry"
    generation.error = f"Fallback from {current_provider}: {reason}"[:4000]
    await session.commit()
    return generation
