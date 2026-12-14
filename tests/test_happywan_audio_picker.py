from app.services.model_ui_contract import build_public_model_ui_schema


def test_happywan_audio_picker_uses_explicit_mp3_and_wav_types():
    schema = build_public_model_ui_schema({
        "id": "happywan",
        "known_fields": ["reference_image_urls", "reference_video_urls", "reference_audio_urls"],
    })
    fields = {field["name"]: field for field in schema["fields"]}
    audio = fields["reference_audio_urls"]
    assert set(audio["accept"].split(",")) == {".mp3", ".wav", "audio/mpeg", "audio/wav", "audio/x-wav"}
    assert audio["control"] == "files"
    assert audio["max_items"] == 10
    assert audio["required"] is False
    assert fields["reference_video_urls"]["accept"] == "video/*"
    assert fields["reference_image_urls"]["accept"] == "image/*"
