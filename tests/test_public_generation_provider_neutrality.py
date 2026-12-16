from app.core.generation_errors import generation_public_error


def test_upstream_names_and_payloads_do_not_reach_public_errors():
    for error in (
        "Fallback from kie: private receipt",
        "Neironych API HTTP 402: insufficient_balance",
        "Nexus request failed: https://provider.example/private",
    ):
        for status in ("failed", "processing"):
            message = generation_public_error(error, status=status)
            assert message is not None
            assert not any(token in message.casefold() for token in ("kie", "neironych", "nexus", "http", "private"))


def test_customer_error_keeps_prompt_limit_guidance():
    assert "4000 символов" in (generation_public_error("prompt_too_long:max_length=4000", status="failed") or "")
    assert generation_public_error(None, status="succeeded") is None
