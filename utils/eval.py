"""utils/eval.py — out-of-band coach/classifier evaluation (Story 5.3).

Strict no-op when tracing is off (AD-10/AD-11): every eval_* returns immediately
if ``settings.ENABLE_TRACING`` is false. When on, `eval_coach_reply` runs an
LLM-as-judge (``MODEL_STRONG`` — never the coach's model, AD-11) over the frozen
judge prompt and posts relevance/specificity scores to LangFuse, embedding the
judge-prompt file hash so a score is always traceable to the exact prompt version
(FR-8.4). Nothing here may raise into the reply path, and callers invoke these
fire-and-forget (never awaited inline) so the user reply gets zero added latency
(FR-8.5).
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import settings

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
_JUDGE_PROMPT = (_PROMPTS_DIR / "eval_judge.md").read_text()
# Frozen across a baseline→tuning comparison; embedded in every score's metadata
# so a score is attributable to the exact judge-prompt version (FR-8.4).
_JUDGE_PROMPT_HASH = hashlib.sha256(_JUDGE_PROMPT.encode()).hexdigest()[:12]

_GOLDEN_SET = Path(__file__).parent.parent / "tests" / "fixtures" / "golden_coach_set.json"

_judge: ChatOpenAI | None = None


def _get_judge() -> ChatOpenAI:
    """Lazy judge model (MODEL_STRONG). Eval-only — never the reply path (NFR-4)."""
    global _judge
    if _judge is None:
        _judge = ChatOpenAI(
            model=settings.MODEL_STRONG,
            base_url=settings.GROQ_BASE_URL,
            api_key=settings.GROQ_API_KEY,
        )
    return _judge


async def eval_coach_reply(trace_id: str, user_message: str, coach_reply: str) -> None:
    """Judge a coach reply on relevance + specificity (1–5) and post to LangFuse.

    No-op when tracing is off; never raises (best-effort, out-of-band)."""
    if not settings.ENABLE_TRACING:
        return
    try:
        resp = await _get_judge().ainvoke([
            SystemMessage(content=_JUDGE_PROMPT),
            HumanMessage(content=f"User message:\n{user_message}\n\nCoach reply:\n{coach_reply}"),
        ])
        verdict = json.loads(resp.content)
        rel = int(verdict["relevance"])
        spec = int(verdict["specificity"])
        flagged = rel <= 2 or spec <= 2
        reason = str(verdict.get("reason", ""))
        meta = {
            "judge_model": settings.MODEL_STRONG,
            "judge_prompt_hash": _JUDGE_PROMPT_HASH,
            "flagged": flagged,
        }

        from langfuse import Langfuse  # lazy: only when tracing enabled
        lf = Langfuse()
        for name, value in (("coach_relevance", rel), ("coach_specificity", spec)):
            lf.create_score(trace_id=trace_id, name=name, value=value,
                            data_type="NUMERIC", comment=reason, metadata=meta)
        if flagged:
            logger.warning("coach reply flagged for review (rel=%s spec=%s): %.60s",
                           rel, spec, user_message)
    except Exception as exc:  # noqa: BLE001 — eval must never affect the reply
        logger.warning("eval_coach_reply failed: %s", exc)


async def eval_classifier_route(trace_id: str, user_message: str,
                                routed_to: str, expected_to: str) -> None:
    """Deterministic classifier check. On misroute, post a LangFuse score of 0.

    No-op when tracing is off; never raises."""
    if not settings.ENABLE_TRACING:
        return
    if routed_to == expected_to:
        return
    try:
        from langfuse import Langfuse  # lazy: only when tracing enabled
        Langfuse().create_score(
            trace_id=trace_id, name="classifier_route", value=0, data_type="NUMERIC",
            comment=f"misroute: {routed_to} != expected {expected_to}",
            metadata={"user_message": user_message[:120], "routed_to": routed_to,
                      "expected_to": expected_to},
        )
        logger.warning("classifier misroute: %.60s → %s (expected %s)",
                       user_message, routed_to, expected_to)
    except Exception as exc:  # noqa: BLE001 — eval must never affect the reply
        logger.warning("eval_classifier_route failed: %s", exc)


# ── Baseline / post-tuning comparison harness (FR-8.2; live run is manual) ─────

def run_golden_eval(coach_fn, scorer_fn) -> list[dict]:
    """Run `coach_fn(user_message, profile_snapshot)` over the frozen golden set
    and score each reply with `scorer_fn(user_message, reply) -> {relevance, specificity}`.

    Pure/injectable so baseline↔post-tuning runs are comparable and testable. The
    live version passes the real coach + a judge-backed scorer; the same frozen
    set + judge model + prompt hash across runs make the delta attributable (AC #7).
    """
    data = json.loads(_GOLDEN_SET.read_text())
    results = []
    for entry in data["entries"]:
        reply = coach_fn(entry["user_message"], entry["profile_snapshot"])
        scores = scorer_fn(entry["user_message"], reply)
        # Stamp the judge-prompt hash so delta() can verify both runs used the
        # same frozen judge prompt (FR-8.4).
        results.append({"id": entry["id"], "judge_prompt_hash": _JUDGE_PROMPT_HASH, **scores})
    return results


def mean_scores(results: list[dict]) -> dict:
    n = len(results) or 1
    return {
        "relevance": sum(r["relevance"] for r in results) / n,
        "specificity": sum(r["specificity"] for r in results) / n,
    }


def delta(before: list[dict], after: list[dict]) -> dict:
    """Mean score change from `before` to `after`.

    Refuses to compute a misleading delta: the two runs must cover the exact same
    entry ids (same frozen set) and share one judge-prompt hash (same frozen
    judge), so the delta is attributable to the prompt change, not input/judge
    drift (AC #7)."""
    ids_before = {r["id"] for r in before}
    ids_after = {r["id"] for r in after}
    if ids_before != ids_after:
        raise ValueError("delta requires identical entry ids across runs (same frozen set)")
    hashes = {r.get("judge_prompt_hash") for r in before + after if "judge_prompt_hash" in r}
    if len(hashes) > 1:
        raise ValueError(f"delta requires one judge_prompt_hash across runs, got {hashes}")
    mb, ma = mean_scores(before), mean_scores(after)
    return {
        "relevance": ma["relevance"] - mb["relevance"],
        "specificity": ma["specificity"] - mb["specificity"],
    }
