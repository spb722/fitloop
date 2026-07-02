"""Story 5.1 — MODEL_STRONG (eval judge) + judge prompt setup.

Guards AD-11 (judge model ≠ coach model) and NFR-4 (MODEL_STRONG never on the
synchronous user-facing path — the four workers use MODEL_FAST).
"""

from __future__ import annotations

from pathlib import Path

import settings

_ROOT = Path(__file__).resolve().parent.parent
_JUDGE_PROMPT = _ROOT / "prompts" / "eval_judge.md"

# Files that produce synchronous, user-facing replies — must NOT use MODEL_STRONG.
_USER_FACING = [
    _ROOT / "workers" / "coach.py",
    _ROOT / "workers" / "plan_generator.py",
    _ROOT / "workers" / "weekly_summary.py",
    _ROOT / "agents" / "training_agent.py",
]


# ── MODEL_STRONG pinned + distinct from coach model (AC #1, #2) ────────────────

def test_model_strong_is_eval_judge_and_differs_from_fast():
    # gpt-oss-120b is Groq's replacement for the deprecated llama-4-maverick.
    assert settings.MODEL_STRONG == "openai/gpt-oss-120b"
    # MODEL_FAST is asserted as present + distinct (AD-11), NOT pinned to an exact
    # value — Scout is deprecated 2026-07-17, so the fast tier will migrate; this
    # test must not resist that migration.
    assert settings.MODEL_FAST and isinstance(settings.MODEL_FAST, str)
    assert settings.MODEL_STRONG != settings.MODEL_FAST  # AD-11


# ── NFR-4: no user-facing worker uses MODEL_STRONG (AC #4) ─────────────────────

def test_user_facing_workers_do_not_use_model_strong():
    for path in _USER_FACING:
        src = path.read_text()
        assert "MODEL_STRONG" not in src, f"{path.name} must use MODEL_FAST, not MODEL_STRONG (NFR-4)"


# ── Judge prompt authored as a file (AC #3) ───────────────────────────────────

def test_eval_judge_prompt_exists_with_criteria_and_scale():
    assert _JUDGE_PROMPT.exists(), "prompts/eval_judge.md must exist"
    text = _JUDGE_PROMPT.read_text().lower()
    assert "relevance" in text
    assert "specificity" in text
    assert "1" in text and "5" in text  # 1–5 scale
