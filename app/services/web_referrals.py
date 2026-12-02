"""Public link routing for verified web registration; codes are not credentials."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

_PUBLIC = re.compile(r"refw_([0-9a-f]{32})")
_LEGACY = re.compile(r"ref_([1-9][0-9]{0,18})")
_LEGACY_MAX = (1 << 63) - 1


@dataclass(frozen=True, slots=True)
class WebReferral:
    public_id: uuid.UUID | None = None
    telegram_id: int | None = None


def web_referral_code(author_id: uuid.UUID) -> str:
    # ROXY already exposes the canonical UUID for public social profiles.
    # This namespace is distinct from legacy Telegram bot launch payloads.
    return f"refw_{author_id.hex}"


def parse_web_referral(code: str | None) -> WebReferral | None:
    if not isinstance(code, str) or len(code) > 37:
        return None
    match = _PUBLIC.fullmatch(code)
    if match is not None:
        return WebReferral(public_id=uuid.UUID(hex=match[1]))
    match = _LEGACY.fullmatch(code)
    if match is not None:
        telegram_id = int(match[1])
        if telegram_id <= _LEGACY_MAX:
            return WebReferral(telegram_id=telegram_id)
    return None


def registration_referral(target: str) -> str | None:
    """Extract one unambiguous code from a bounded local Mini App route."""
    if not isinstance(target, str) or len(target) > 1000 or "\\" in target:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in target):
        return None
    try:
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc or parsed.fragment or not re.fullmatch(
            r"/mini-app(?:/[a-z-]+)?/?", parsed.path,
        ):
            return None
        pairs = parse_qsl(parsed.query, max_num_fields=40)
    except ValueError:
        return None
    codes = set()
    for key, value in pairs:
        if key == "ref" and value.isascii() and value.isdecimal():
            value = "ref_" + value
        if key in {"ref", "startapp", "start_payload"} and parse_web_referral(value):
            codes.add(value)
    return codes.pop() if len(codes) == 1 else None
