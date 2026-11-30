from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.trend_reference_rollout import propose_named_references
from app.services.trends import TrendService


def legacy(prompt="Image1 персонаж", minimum=1, maximum=4):
    return {
        "schema_version": 1,
        "model_id": "nano-banana-pro",
        "prompt": prompt,
        "preview_url": "https://cdn.example/preview.jpg",
        "input_mode": "image",
        "parameters": {"aspect_ratio": "1:1", "resolution": "1K"},
        "min_references": minimum,
        "max_references": maximum,
    }


@pytest.mark.parametrize("minimum,maximum", [(1, 4), (2, 4), (2, 2)])
def test_proposal_preserves_effective_range_and_all_recipe_fields(minimum, maximum):
    raw = legacy(minimum=minimum, maximum=maximum)
    original = deepcopy(raw)
    status, schema = propose_named_references("Тренд", raw)
    assert status == "candidate"
    assert schema is not None
    assert raw == original
    assert schema["mode"] == ("strict" if minimum == maximum else "range")
    assert [s["required"] for s in schema["slots"]] == [
        i < minimum for i in range(maximum)
    ]
    assert [s["id"] for s in schema["slots"]] == [f"image_{i + 1}" for i in range(maximum)]
    proposed = TrendService.normalize_recipe("Тренд", {**raw, "reference_schema": schema})
    assert proposed.pop("reference_schema") == schema
    assert proposed == TrendService.normalize_recipe("Тренд", raw)


@pytest.mark.parametrize(
    "raw,status",
    [
        (legacy("Image2 персонаж", 1, 4), "review_required_count"),
        (legacy("Image5 персонаж", 1, 4), "review_reference_count"),
        (legacy("@Video1 персонаж"), "review_reference_count"),
        (legacy("Обычный портрет"), "no_numbered_references"),
        ({"schema_version": 2}, "workflow"),
        ({**legacy(), "reference_schema": {"mode": "strict", "slots": []}}, "already_named"),
        ({**legacy(), "model_id": ""}, "invalid_legacy"),
    ],
)
def test_requires_review_or_leaves_unrelated_recipes_untouched(raw, status):
    assert propose_named_references("Тренд", raw) == (status, None)
