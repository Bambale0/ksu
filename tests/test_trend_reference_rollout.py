from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.trend_reference_rollout import (
    propose_named_references, reviewed_named_schema, rollout_revision,
)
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


def test_rollout_revision_ignores_usage_but_not_editor_changes():
    raw = legacy()
    revision = rollout_revision("Тренд", raw, is_active=True)
    assert rollout_revision("Тренд", {**raw, "usage_count": 123}, is_active=True) == revision
    assert rollout_revision("Тренд", {**raw, "prompt": "new Image1"}, is_active=True) != revision
    assert rollout_revision("Другое название", raw, is_active=True) != revision
    assert rollout_revision("Тренд", raw, is_active=False) != revision


def test_review_changes_labels_only_and_requires_all_slots():
    raw = legacy()
    labels = {f"image_{i}": {"label": f"Роль {i}"} for i in range(1, 5)}
    reviewed = reviewed_named_schema("Тренд", raw, labels)
    assert [s["label"] for s in reviewed["slots"]] == [f"Роль {i}" for i in range(1, 5)]
    assert [s["required"] for s in reviewed["slots"]] == [True, False, False, False]
    assert all(s["source"] == "user" for s in reviewed["slots"])
    assert "reference_schema" not in raw
    labels.pop("image_4")
    with pytest.raises(ValueError, match="every proposed slot"):
        reviewed_named_schema("Тренд", raw, labels)


@pytest.mark.parametrize("prompt", ["Image2", "Image5", "ordinary portrait"])
def test_review_cannot_enable_incompatible_recipe(prompt):
    with pytest.raises(ValueError, match="requires review"):
        reviewed_named_schema("Тренд", legacy(prompt), {})
