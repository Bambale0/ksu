from pathlib import Path
import base64
import xml.etree.ElementTree as ET

BASE = Path(__file__).resolve().parents[1] / "frontend" / "mini-app"


def test_loader_is_shared_by_boot_and_auth():
    source = (BASE / "components" / "roxy-loading-video.tsx").read_text()
    assert "autoPlay" in source and "muted" in source and "playsInline" in source and "loop" in source
    assert 'preload="auto"' in source
    assert "onLoadedData" in source
    for path in ("roxy-app.tsx", "roxy-social-app.tsx", "telegram-auth-boundary.tsx"):
        assert "RoxyLoadingVideo" in (BASE / "components" / path).read_text()


def test_loading_videos_are_bundled_with_correct_formats():
    expected = {
        "roxy-loading-mobile-9x16.webm": b"\x1a\x45\xdf\xa3",
        "roxy-loading-mobile-9x16.mp4": b"",
        "roxy-loading-web-16x9.webm": b"\x1a\x45\xdf\xa3",
        "roxy-loading-web-16x9.mp4": b"",
    }
    for name, prefix in expected.items():
        video = BASE / "public" / "loading" / name
        assert video.is_file() and video.stat().st_size > 100_000, name
        if prefix:
            assert video.read_bytes()[:4] == prefix
        else:
            with video.open("rb") as media:
                assert media.read(12)[4:8] == b"ftyp"

def test_winter_splash_preserves_art_and_refreshes_cached_assets():
    loader = (BASE / 'components' / 'roxy-loading-video.tsx').read_text()
    css = (BASE / 'app' / 'loader.css').read_text()
    assert loader.count('?v=winter-2026') == 4
    assert 'object-fit: contain;' in css.split('.splash-video-media {', 1)[1].split('}', 1)[0]


def test_winter_posters_replace_all_legacy_startup_visuals():
    source = (BASE / "components" / "roxy-loading-video.tsx").read_text()
    css = (BASE / "app" / "loader.css").read_text()
    assert "splash-video-fallback-mark" not in source + css
    assert "roxy-boot-pulse" not in css
    for name in ("app-entry-gate.tsx", "generation-action-app.tsx"):
        gate = (BASE / "components" / name).read_text()
        assert 'className="splash" role="status"' not in gate
        assert "<RoxyLoadingVideo" in gate
    for suffix, width, height in (("mobile-9x16", 360, 640), ("web-16x9", 640, 360)):
        name = f"roxy-winter-poster-{suffix}.svg"
        assert name in source
        poster = ET.parse(BASE / "public" / "loading" / name).getroot()
        assert poster.attrib["viewBox"] == f"0 0 {width} {height}"
        href = poster.find("{http://www.w3.org/2000/svg}image").attrib["href"]
        assert href.startswith("data:image/jpeg;base64,")
        frame = base64.b64decode(href.split(",", 1)[1], validate=True)
        assert frame.startswith(b"\xff\xd8") and frame.endswith(b"\xff\xd9")
