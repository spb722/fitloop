"""Story 3.5 — memory consolidation routing (_should_run_memory_writer).

Coaching-class intents (coaching/progress/checkin_reply) route to memory_writer
even without a preference keyword; the keyword fast-path is preserved; one-off
logs with neither go to END (no spurious entries).
"""

from __future__ import annotations

from langgraph.graph import END

from graph import _should_run_memory_writer


# ── keyword fast-path preserved (FR-6.1) ──────────────────────────────────────

def test_keyword_signal_routes_to_memory_writer():
    assert _should_run_memory_writer({"text": "I prefer training in the morning"}) == "memory_writer"


# ── intent-based routing (FR-6.2) ─────────────────────────────────────────────

def test_coaching_intent_routes_without_keyword():
    assert _should_run_memory_writer({"intent": "coaching", "text": "how do I recover faster?"}) == "memory_writer"


def test_progress_intent_routes():
    assert _should_run_memory_writer({"intent": "progress", "text": "down 2kg this month"}) == "memory_writer"


def test_checkin_reply_intent_routes():
    assert _should_run_memory_writer({"intent": "checkin_reply", "text": "went ok thanks"}) == "memory_writer"


# ── one-off logs / no signal → END (AC #5) ────────────────────────────────────

def test_one_off_log_does_not_route():
    assert _should_run_memory_writer({"intent": "log_meal", "text": "ate dal today"}) == END


def test_no_intent_no_keyword_goes_to_end():
    assert _should_run_memory_writer({"text": "hello there"}) == END


def test_missing_text_and_intent_goes_to_end():
    assert _should_run_memory_writer({}) == END
