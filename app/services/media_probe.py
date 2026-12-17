from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO, Any

from PIL import Image


@dataclass(frozen=True, slots=True)
class MediaProbe:
    status: str
    duration_ms: int | None = None
    width: int | None = None
    height: int | None = None
    container: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    fps: float | None = None
    has_video: bool | None = None
    container_brand: str | None = None

    @property
    def duration_seconds(self) -> int | None:
        if self.duration_ms is None or self.duration_ms <= 0:
            return None
        return max(1, math.ceil(self.duration_ms / 1000))


def _positive_int(value: Any) -> int | None:
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return None
    return normalized if normalized > 0 else None


def _seconds(value: Any) -> float | None:
    try:
        normalized = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(normalized) or normalized <= 0:
        return None
    return normalized


def _parse_probe(payload: dict[str, Any]) -> MediaProbe:
    streams = payload.get("streams")
    streams = streams if isinstance(streams, list) else []
    format_info = payload.get("format")
    format_info = format_info if isinstance(format_info, dict) else {}

    video = next(
        (
            item for item in streams
            if isinstance(item, dict)
            and item.get("codec_type") == "video"
            and (item.get("disposition") or {}).get("attached_pic") != 1
        ),
        {},
    )
    audio = next(
        (item for item in streams if isinstance(item, dict) and item.get("codec_type") == "audio"),
        {},
    )

    duration_candidates = [_seconds(format_info.get("duration"))]
    duration_candidates.extend(
        _seconds(item.get("duration"))
        for item in streams
        if isinstance(item, dict)
    )
    duration_values = [value for value in duration_candidates if value is not None]
    duration_ms = math.ceil(max(duration_values) * 1000) if duration_values else None

    container = str(format_info.get("format_name") or "").strip() or None
    tags = format_info.get("tags")
    brand = str(tags.get("major_brand") or "").strip() if isinstance(tags, dict) else ""
    video_codec = str(video.get("codec_name") or "").strip() or None
    audio_codec = str(audio.get("codec_name") or "").strip() or None

    try:
        fps = float(Fraction(str(video.get("avg_frame_rate") or video.get("r_frame_rate") or "0")))
        fps = fps if math.isfinite(fps) and fps > 0 else None
    except (ValueError, ZeroDivisionError, OverflowError):
        fps = None
    return MediaProbe(
        status="ready",
        fps=fps,
        duration_ms=duration_ms,
        width=_positive_int(video.get("width")),
        height=_positive_int(video.get("height")),
        container=container[:64] if container else None,
        video_codec=video_codec[:64] if video_codec else None,
        audio_codec=audio_codec[:64] if audio_codec else None,
        has_video=bool(video),
        container_brand=brand[:16] or None,
    )


def still_image_size(stream: BinaryIO) -> tuple[int, int] | None:
    """Decode a single-frame image without trusting its filename or MIME type."""
    current = stream.tell()
    try:
        stream.seek(0)
        with Image.open(stream) as image:
            width, height = image.size
            limit = Image.MAX_IMAGE_PIXELS
            if (limit is not None and width * height > limit) or getattr(image, "is_animated", False):
                return None
            # JPEG verify() only checks headers; load() also checks the pixels.
            image.load()
            return width, height
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    finally:
        stream.seek(current)


def still_image_size_on_disk(path: Path) -> tuple[int, int] | None:
    try:
        with path.open("rb") as stream:
            return still_image_size(stream)
    except OSError:
        return None


def normalize_still_image_probe(stream: BinaryIO, probe: MediaProbe) -> MediaProbe:
    # ffprobe can report one frame (40 ms) for an ordinary uploaded photo.
    # Do not discard duration unless the original bytes decode as a still.
    if probe.status != "ready" or not probe.duration_ms:
        return probe
    dimensions = still_image_size(stream)
    if dimensions is None:
        return probe
    return replace(probe, width=dimensions[0], height=dimensions[1], duration_ms=None, fps=None)


def probe_media_stream(stream: BinaryIO, filename: str = "upload") -> MediaProbe:
    """Probe media with ffprobe without trusting the multipart MIME declaration.

    Production images install ffprobe via the ffmpeg package. Probe failure does
    not make the upload disappear; the resulting reference is marked unverified
    and duration-derived billing will fail closed until verified metadata exists.
    """

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return MediaProbe(status="unavailable")

    suffix = Path(filename or "upload").suffix[:16]
    current = stream.tell()
    try:
        stream.seek(0)
        with tempfile.NamedTemporaryFile(prefix="roxy-probe-", suffix=suffix) as temporary:
            shutil.copyfileobj(stream, temporary)
            temporary.flush()
            command = [
                ffprobe,
                "-protocol_whitelist",
                "file,pipe",
                "-v",
                "error",
                "-show_entries",
                "format=duration,format_name:format_tags=major_brand:"
                "stream=codec_type,codec_name,width,height,duration,avg_frame_rate,r_frame_rate:"
                "stream_disposition=attached_pic",
                "-of",
                "json",
                temporary.name,
            ]
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        if completed.returncode != 0:
            return MediaProbe(status="failed")
        payload = json.loads(completed.stdout or "{}")
        if not isinstance(payload, dict):
            return MediaProbe(status="failed")
        return _parse_probe(payload)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return MediaProbe(status="failed")
    finally:
        stream.seek(current)
