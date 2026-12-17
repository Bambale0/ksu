from io import BytesIO
import shutil

import pytest
from PIL import Image

from app.services.media_probe import (
    normalize_still_image_probe,
    probe_media_stream,
    still_image_size,
    still_image_size_on_disk,
)


@pytest.mark.parametrize('format,suffix', [('JPEG', 'JPG'), ('PNG', 'png')])
def test_still_upload_does_not_inherit_single_frame_duration(format, suffix):
    if not shutil.which('ffprobe'):
        pytest.skip('ffprobe unavailable')
    stream = BytesIO()
    Image.new('RGB', (32, 24)).save(stream, format=format)
    stream.seek(0)
    probe = normalize_still_image_probe(stream, probe_media_stream(stream, f'photo.{suffix}'))
    assert (probe.status, probe.width, probe.height, probe.duration_ms) == ('ready', 32, 24, None)
    assert stream.tell() == 0


def test_legacy_recheck_decodes_local_bytes_without_reencoding(tmp_path):
    file = tmp_path / 'old-reference.jpeg'
    Image.new('RGB', (18, 30)).save(file)
    assert still_image_size_on_disk(file) == (18, 30)
    file.write_bytes(file.read_bytes()[:20])
    assert still_image_size_on_disk(file) is None
    assert still_image_size_on_disk(tmp_path / 'missing.jpeg') is None


def test_animated_and_invalid_uploads_are_not_verified_as_still():
    stream = BytesIO()
    Image.new('RGB', (10, 12), 'red').save(stream, format='GIF', save_all=True,
        append_images=[Image.new('RGB', (10, 12), 'blue')], duration=40, loop=0)
    stream.seek(5)
    assert still_image_size(stream) is None
    assert stream.tell() == 5
    assert still_image_size(BytesIO(b'not an image')) is None


def test_real_motion_duration_is_not_cleared():
    from app.services.media_probe import MediaProbe

    stream = BytesIO()
    Image.new("RGB", (10, 12), "red").save(
        stream, format="GIF", save_all=True,
        append_images=[Image.new("RGB", (10, 12), "blue")], duration=40, loop=0,
    )
    probe = MediaProbe(status="ready", duration_ms=80, width=10, height=12)
    assert normalize_still_image_probe(stream, probe) is probe
