"""Story 5.3 — out-of-band eval functions + comparison harness.

Deterministic: the judge LLM and the LangFuse client are mocked. Guards no-op
when tracing off, judge scoring + prompt-hash metadata, misroute scoring, and the
golden-set comparison loop. Live baseline/delta runs are manual (real Groq+LangFuse).
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


def _judge_returning(content: str):
    j = MagicMock()
    j.ainvoke = AsyncMock(return_value=SimpleNamespace(content=content))
    return j


# ── no-op when tracing off (AC #3) ────────────────────────────────────────────

def test_eval_coach_reply_noop_when_tracing_off():
    import utils.eval as ev
    with patch.object(ev.settings, "ENABLE_TRACING", False), \
         patch.object(ev, "_get_judge") as get_judge, \
         patch("langfuse.Langfuse") as LF:
        asyncio.run(ev.eval_coach_reply("t1", "how much protein?", "Aim for 1.6g/kg."))
    get_judge.assert_not_called()
    LF.assert_not_called()


def test_eval_classifier_route_noop_when_tracing_off():
    import utils.eval as ev
    with patch.object(ev.settings, "ENABLE_TRACING", False), \
         patch("langfuse.Langfuse") as LF:
        asyncio.run(ev.eval_classifier_route("t1", "hi", "coach", "coaching"))
    LF.assert_not_called()


# ── coach eval scores + prompt-hash metadata (AC #1, #5) ──────────────────────

def test_eval_coach_reply_scores_and_embeds_prompt_hash():
    import utils.eval as ev
    lf_client = MagicMock()
    with patch.object(ev.settings, "ENABLE_TRACING", True), \
         patch.object(ev, "_get_judge", return_value=_judge_returning(
             '{"relevance": 4, "specificity": 5, "reason": "solid"}')), \
         patch("langfuse.Langfuse", return_value=lf_client):
        asyncio.run(ev.eval_coach_reply("trace-1", "how much protein?", "Aim for 1.6g/kg."))

    assert lf_client.create_score.call_count == 2
    names, values = set(), {}
    for c in lf_client.create_score.call_args_list:
        assert c.kwargs["trace_id"] == "trace-1"
        assert c.kwargs["metadata"]["judge_prompt_hash"] == ev._JUDGE_PROMPT_HASH  # FR-8.4
        names.add(c.kwargs["name"])
        values[c.kwargs["name"]] = c.kwargs["value"]
    assert names == {"coach_relevance", "coach_specificity"}
    assert values["coach_relevance"] == 4 and values["coach_specificity"] == 5


def test_eval_coach_reply_flags_low_scores(caplog):
    import utils.eval as ev
    lf_client = MagicMock()
    with patch.object(ev.settings, "ENABLE_TRACING", True), \
         patch.object(ev, "_get_judge", return_value=_judge_returning(
             '{"relevance": 2, "specificity": 1, "reason": "generic"}')), \
         patch("langfuse.Langfuse", return_value=lf_client), \
         caplog.at_level(logging.WARNING, logger="utils.eval"):
        asyncio.run(ev.eval_coach_reply("t1", "q", "just eat healthy"))

    assert any(c.kwargs["metadata"]["flagged"] for c in lf_client.create_score.call_args_list)
    assert any("flag" in r.getMessage().lower() for r in caplog.records)


def test_eval_coach_reply_swallows_judge_error():
    import utils.eval as ev
    bad = MagicMock()
    bad.ainvoke = AsyncMock(side_effect=RuntimeError("judge down"))
    with patch.object(ev.settings, "ENABLE_TRACING", True), \
         patch.object(ev, "_get_judge", return_value=bad), \
         patch("langfuse.Langfuse") as LF:
        asyncio.run(ev.eval_coach_reply("t1", "q", "a"))  # must not raise
    LF.return_value.create_score.assert_not_called()


# ── classifier misroute (AC #2) ───────────────────────────────────────────────

def test_eval_classifier_route_correct_posts_nothing():
    import utils.eval as ev
    lf_client = MagicMock()
    with patch.object(ev.settings, "ENABLE_TRACING", True), \
         patch("langfuse.Langfuse", return_value=lf_client):
        asyncio.run(ev.eval_classifier_route("t1", "log my lunch", "nutrition_agent", "nutrition_agent"))
    lf_client.create_score.assert_not_called()


def test_eval_classifier_route_misroute_scores_zero():
    import utils.eval as ev
    lf_client = MagicMock()
    with patch.object(ev.settings, "ENABLE_TRACING", True), \
         patch("langfuse.Langfuse", return_value=lf_client):
        asyncio.run(ev.eval_classifier_route("t1", "how do I bulk?", "out_of_scope", "coach"))
    c = lf_client.create_score.call_args
    assert c.kwargs["name"] == "classifier_route" and c.kwargs["value"] == 0


# ── fire-and-forget wiring in the bot (AC #4) ─────────────────────────────────

def _coaching_ctx_and_update(reply="Here's a plan.", intent="coaching"):
    g = MagicMock()
    g.ainvoke = AsyncMock(return_value={"reply": reply, "intent": intent})
    bot = SimpleNamespace(send_message=AsyncMock(), send_chat_action=AsyncMock(), get_file=AsyncMock())
    app = SimpleNamespace(bot_data={"graph": g})
    ctx = SimpleNamespace(bot=bot, application=app)
    msg = SimpleNamespace(chat_id=7, text="how do I bulk?", voice=None, photo=None, caption=None)
    update = SimpleNamespace(update_id=7777, message=msg)
    return ctx, update


def test_handle_message_fires_eval_when_tracing_on_and_coaching():
    import channel.telegram_in as tin
    ctx, update = _coaching_ctx_and_update()
    with patch.object(tin, "langfuse_config", MagicMock(return_value={})), \
         patch.object(tin.settings, "ENABLE_TRACING", True), \
         patch.object(tin, "eval_coach_reply", AsyncMock()) as ev:
        asyncio.run(tin._handle_message(update, ctx))
    ev.assert_called_once()                    # scheduled fire-and-forget
    ctx.bot.send_message.assert_awaited_once()  # reply still delivered


def test_handle_message_no_eval_when_tracing_off():
    import channel.telegram_in as tin
    ctx, update = _coaching_ctx_and_update()
    with patch.object(tin, "langfuse_config", MagicMock(return_value={})), \
         patch.object(tin.settings, "ENABLE_TRACING", False), \
         patch.object(tin, "eval_coach_reply", AsyncMock()) as ev:
        asyncio.run(tin._handle_message(update, ctx))
    ev.assert_not_called()


def test_handle_message_no_eval_for_non_coaching_intent():
    import channel.telegram_in as tin
    ctx, update = _coaching_ctx_and_update(intent="log_meal")
    with patch.object(tin, "langfuse_config", MagicMock(return_value={})), \
         patch.object(tin.settings, "ENABLE_TRACING", True), \
         patch.object(tin, "eval_coach_reply", AsyncMock()) as ev:
        asyncio.run(tin._handle_message(update, ctx))
    ev.assert_not_called()  # only coach-class turns are judged


# ── comparison harness (AC #6, #7) ────────────────────────────────────────────

def test_run_golden_eval_and_delta():
    import utils.eval as ev

    def coach_fn(msg, profile):
        return f"reply to {msg[:10]}"

    before = ev.run_golden_eval(coach_fn, lambda msg, reply: {"relevance": 3, "specificity": 3})
    after = ev.run_golden_eval(coach_fn, lambda msg, reply: {"relevance": 4, "specificity": 5})

    assert len(before) == 30 and all("id" in r for r in before)
    d = ev.delta(before, after)
    assert d["relevance"] == 1.0 and d["specificity"] == 2.0


def test_delta_rejects_mismatched_id_sets():
    import utils.eval as ev
    before = [{"id": "a", "relevance": 3, "specificity": 3, "judge_prompt_hash": ev._JUDGE_PROMPT_HASH}]
    after = [{"id": "b", "relevance": 4, "specificity": 4, "judge_prompt_hash": ev._JUDGE_PROMPT_HASH}]
    try:
        ev.delta(before, after)
    except ValueError:
        pass
    else:
        raise AssertionError("delta must reject runs with different entry ids")


def test_delta_rejects_mismatched_judge_prompt_hash():
    import utils.eval as ev
    before = [{"id": "a", "relevance": 3, "specificity": 3, "judge_prompt_hash": "hash-v1"}]
    after = [{"id": "a", "relevance": 4, "specificity": 4, "judge_prompt_hash": "hash-v2"}]
    try:
        ev.delta(before, after)
    except ValueError:
        pass
    else:
        raise AssertionError("delta must reject runs with different judge prompt hashes")
