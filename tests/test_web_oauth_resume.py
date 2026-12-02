"""OAuth resume destinations preserve known application routes, not external redirects."""
import pytest

from app.api.v1.web_auth import _target_path


@pytest.mark.parametrize("target", [
    "/mini-app/?route=history&ref=QA",
    "/mini-app/?route=generation-action&generation=gen_source&action=remix",
    "/mini-app/ai-reference/?scenario=hd&ref=QA",
    "/mini-app/remix/?source=11111111-1111-4111-8111-111111111111&surface=profile",
    "/mini-app/prompt-tools/?mode=seedance",
    "/mini-app/trend/?id=11111111-1111-4111-8111-111111111111&workflow=22222222-2222-4222-8222-222222222222",
    "/mini-app/payments/?provider=card",
])
def test_oauth_preserves_supported_destination(target):
    assert _target_path(target) == target


@pytest.mark.parametrize("target", [
    "https://evil.example/mini-app/", "//evil.example/mini-app/",
    "/mini-app/../login", "/mini-app/unknown/", "/mini-app/trend/?id=invalid",
    "/mini-app/%2e%2e/login", "/mini-app/#fragment",
])
def test_oauth_rejects_unsafe_destination(target):
    assert _target_path(target) == "/mini-app/"


def test_oauth_filters_unknown_query_parameters():
    assert _target_path("/mini-app/?route=history&ref=QA&init_data=secret&unknown=value") == "/mini-app/?route=history&ref=QA"
