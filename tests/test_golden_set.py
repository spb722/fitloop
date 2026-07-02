"""Story 5.2 — frozen golden coach eval set fixture validation.

Guards the shape/coverage/freeze of tests/fixtures/golden_coach_set.json so the
baseline↔post-tuning comparison (Story 5.3) uses byte-identical, well-formed inputs.
"""

from __future__ import annotations

import json
from pathlib import Path

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "golden_coach_set.json"

_REQUIRED_CATEGORIES = {"vague", "progress", "plan_change"}


def _load() -> dict:
    return json.loads(_FIXTURE.read_text())


def test_fixture_is_valid_json_object_with_version_and_frozen():
    data = _load()
    assert isinstance(data, dict)
    assert isinstance(data["version"], int)
    assert data["frozen"] is True
    assert isinstance(data["entries"], list)


def test_entry_count_in_range():
    entries = _load()["entries"]
    assert 30 <= len(entries) <= 50


def test_every_entry_has_required_schema():
    for e in _load()["entries"]:
        assert isinstance(e.get("id"), str) and e["id"]
        assert isinstance(e.get("category"), str) and e["category"]
        assert isinstance(e.get("user_message"), str) and e["user_message"].strip()
        assert isinstance(e.get("profile_snapshot"), dict) and e["profile_snapshot"]
        assert isinstance(e.get("expected_themes"), list) and e["expected_themes"]


def test_ids_are_unique():
    ids = [e["id"] for e in _load()["entries"]]
    assert len(ids) == len(set(ids))


def test_required_categories_are_covered():
    cats = {e["category"] for e in _load()["entries"]}
    missing = _REQUIRED_CATEGORIES - cats
    assert not missing, f"golden set missing required categories: {missing}"


def test_profile_snapshots_carry_user_context():
    # AC #5: context (not just the message) is held per entry.
    for e in _load()["entries"]:
        prof = e["profile_snapshot"]
        assert "goal" in prof and "training_level" in prof
