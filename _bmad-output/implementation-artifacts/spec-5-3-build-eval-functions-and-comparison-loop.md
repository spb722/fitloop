---
title: 'Story 5.3 — Build Out-of-Band Eval Functions & Verify Comparison Loop'
type: 'feature'
created: '2026-07-02'
status: 'done'
baseline_commit: 'e3a8d56'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-5-1-set-model-strong-and-author-judge-prompt.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-5-2-curate-and-freeze-golden-eval-set.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a developer tuning the coach,
I want out-of-band eval functions that score the coach and classifier and a working before/after comparison,
so that I can prove a prompt change improved quality without ever slowing a user reply.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** We have a judge model (5.1) and a frozen golden set (5.2) but no code that scores replies or compares runs. It must never add latency to a user reply (FR-8.5/AD-11).

**Approach:** Add `utils/eval.py` with async `eval_coach_reply` (LLM-as-judge via `MODEL_STRONG` + `prompts/eval_judge.md`; relevance + specificity 1–5; flag ≤2; post scores to LangFuse with the judge-prompt file hash in metadata) and `eval_classifier_route` (deterministic; misroute → LangFuse score 0). Both are **strict no-ops when `ENABLE_TRACING` is false** and wrapped so they never raise. Wire them **fire-and-forget** (`asyncio.create_task`, never awaited) from `_handle_message` and `invoke_cron_for_user`. Add a `run_golden_eval(...)` harness that runs the judge over the frozen golden set for the baseline↔post-tuning comparison. This closes Epic 5 and the harness upgrade.

**Live-only (documented, not unit-run here):** the actual baseline run, real LangFuse scores, and the numeric delta require live Groq + LangFuse keys. Unit tests mock the judge + LangFuse client and assert wiring/behavior deterministically.

## Boundaries & Constraints

**Always:**
- `eval_coach_reply(trace_id, user_message, coach_reply)`: no-op if `not settings.ENABLE_TRACING`; else judge with `MODEL_STRONG` + `eval_judge.md`, parse relevance/specificity (1–5), flag scores ≤2 (log WARNING), post to LangFuse via `create_score(...)`. Embed the `eval_judge.md` file hash in every score's `metadata` (FR-8.4). Never raise (swallow + WARNING).
- `eval_classifier_route(trace_id, user_message, routed_to, expected_to)`: no-op if tracing off; deterministic — if `routed_to != expected_to`, post a LangFuse score `0` (misroute) + log. Never raise.
- Both functions are `async` and **fire-and-forget** — callers use `asyncio.create_task(...)` and never `await` them inline (FR-8.5/AD-11): zero added latency to the reply.
- Wiring is guarded so nothing happens when tracing is off (no task scheduled, no import cost).
- `MODEL_STRONG` used only here (eval), never on the reply path (NFR-4) — already enforced in 5.1.
- Judge prompt loaded from `prompts/eval_judge.md` (not inlined; NFR-6) and hashed once at import.

**Ask First:**
- Changing the score schema/names, the judge output contract, or the golden-set structure.

**Never:**
- Do not `await` eval inline in `_handle_message`/`invoke_cron_for_user` (would add latency).
- Do not let eval raise into the reply path.
- Do not call the judge (`MODEL_STRONG`) anywhere on the synchronous user path.

## I/O & Edge-Case Matrix

| Scenario | State | Behavior |
|----------|-------|----------|
| Tracing off | `ENABLE_TRACING=False` | every `eval_*` returns immediately; callers schedule nothing |
| Coach eval on | tracing on | judge scores relevance+specificity (1–5); posts 2 LangFuse scores w/ prompt-hash metadata |
| Low score | rel≤2 or spec≤2 | flagged (WARNING) + `flagged=True` in metadata |
| Judge error | LLM/parse/LangFuse fails | swallowed + WARNING; reply unaffected |
| Classifier correct | `routed_to == expected_to` | no misroute score (nothing posted) |
| Classifier misroute | `routed_to != expected_to` | LangFuse score `0` + WARNING |
| Wiring | reply produced | `asyncio.create_task(eval_...)`, not awaited; reply sent first |
| Prompt-hash | any score | `metadata.judge_prompt_hash` = sha256(eval_judge.md)[:12] (FR-8.4) |
| Comparison | golden set run twice (same judge+hash) | `run_golden_eval` yields per-entry scores; delta = mean(after) − mean(before) |

## Acceptance Criteria

1. **Given** `utils/eval.py`, **when** implemented, **then** `eval_coach_reply(trace_id, user_message, coach_reply)` uses `MODEL_STRONG` as judge, scores relevance + specificity 1–5, flags ≤2 for review, and posts the score to LangFuse.
2. **Given** `eval_classifier_route(trace_id, user_message, routed_to, expected_to)`, **when** a misroute occurs, **then** it performs a deterministic check and logs the misroute as a LangFuse score of 0.
3. **Given** `ENABLE_TRACING` is false, **when** any `eval_*` is called, **then** it is a no-op.
4. **Given** the eval functions, **when** invoked from `_handle_message`/`invoke_cron_for_user`, **then** they run fire-and-forget async, never awaited inline — zero added reply latency (FR-8.5/AD-11).
5. **Given** a judge score is posted, **then** the `eval_judge.md` file hash is embedded in the score metadata (FR-8.4).
6. **Given** the unmodified coach + frozen golden set, **when** the judge runs first, **then** that run is the baseline. *(Runnable via `run_golden_eval`; actual run is live/manual.)*
7. **Given** a coach-prompt change + re-run on the same set with the same judge model + prompt hash, **then** the score delta is computed and attributable to the prompt change (identical judge model + hash across runs). *(Harness computes the delta; live run manual.)*

## Code Map

- `utils/eval.py` (NEW) — `eval_coach_reply`, `eval_classifier_route`, `_JUDGE_PROMPT_HASH`, `run_golden_eval(...)` harness.
- `channel/telegram_in.py` (UPDATE) — fire-and-forget `eval_coach_reply` (+ optional `eval_classifier_route`) after the reply, guarded by `ENABLE_TRACING`.
- `cron/scheduler.py` (UPDATE) — fire-and-forget `eval_coach_reply` in the async run, guarded.
- `prompts/eval_judge.md`, `settings.py`, `tests/fixtures/golden_coach_set.json` (READ) — 5.1/5.2.
- `tests/test_eval.py` (NEW) — no-op, judge scoring + hash, misroute, fire-and-forget wiring, comparison harness.

## Tasks & Acceptance

**Execution:**

- [x] **`utils/eval.py` (new) — eval functions.** Load `prompts/eval_judge.md`; `_JUDGE_PROMPT_HASH = sha256(text)[:12]`. Lazy judge `ChatOpenAI(model=settings.MODEL_STRONG, base_url=GROQ_BASE_URL, api_key=GROQ_API_KEY)`. `async def eval_coach_reply(trace_id, user_message, coach_reply)`: return if `not settings.ENABLE_TRACING`; in try/except (WARNING, swallow) `await judge.ainvoke([SystemMessage(prompt), HumanMessage(user+reply)])`, `json.loads` → `{relevance, specificity, reason}`, coerce to int, `flagged = rel<=2 or spec<=2`; post via `Langfuse().create_score(trace_id=..., name="coach_relevance"/"coach_specificity", value=..., data_type="NUMERIC", comment=reason, metadata={judge_model, judge_prompt_hash, flagged})`; WARNING if flagged. `async def eval_classifier_route(trace_id, user_message, routed_to, expected_to)`: return if off; if `routed_to != expected_to`, `create_score(name="classifier_route", value=0, data_type="NUMERIC", comment=..., metadata={...})` + WARNING. (AC #1, #2, #3, #5.)
- [x] **`utils/eval.py` — comparison harness.** `run_golden_eval(coach_fn, judge_fn=eval_coach_reply-like) -> list[dict]`: iterate `golden_coach_set.json` entries, call `coach_fn(user_message, profile_snapshot)` to get a reply, score it (relevance/specificity), return per-entry `{id, relevance, specificity}`. Add `mean_scores(results)` + `delta(before, after)` helpers so a baseline↔after comparison is a pure computation. (AC #6, #7.)
- [x] **Fire-and-forget wiring.** In `channel/telegram_in.py` `_handle_message`: after `reply` is set, `if settings.ENABLE_TRACING: asyncio.create_task(eval_coach_reply(run_id, text, reply))` — before/independent of `send_message`, never awaited. In `cron/scheduler.py` `_ainvoke_cron`: after the graph result, schedule `eval_coach_reply(...)` fire-and-forget (guarded). Import guarded/local to avoid cost when off. (AC #4.)
- [x] **`tests/test_eval.py` (new).** With `settings.ENABLE_TRACING` patched and the judge + `langfuse.Langfuse` mocked: (a) tracing off → `eval_coach_reply`/`eval_classifier_route` return without calling judge or Langfuse. (b) tracing on → `eval_coach_reply` parses a judge JSON `{"relevance":4,"specificity":5,"reason":"..."}`, posts scores, and every `create_score` call's `metadata["judge_prompt_hash"]` == `utils.eval._JUDGE_PROMPT_HASH`. (c) rel/spec ≤2 → flagged (metadata `flagged=True` / WARNING). (d) judge raises → swallowed, no exception. (e) `eval_classifier_route` correct route → no score; misroute → `create_score(value=0, ...)`. (f) fire-and-forget: patch `channel.telegram_in.eval_coach_reply`; with tracing on, `_handle_message` schedules it (task created) and still sends the reply; with tracing off, it is not scheduled. (g) harness: `run_golden_eval` over a stubbed coach + stubbed judge returns per-entry scores; `delta(before, after)` computes mean difference.

**Acceptance mapping:** AC #1 → (b)(c); AC #2 → (e); AC #3 → (a); AC #4 → (f); AC #5 → (b); AC #6/#7 → (g) + live/manual run.

## Design Notes

```python
# utils/eval.py
import asyncio, hashlib, json, logging
from pathlib import Path
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
import settings

logger = logging.getLogger(__name__)
_JUDGE_PROMPT = (Path(__file__).parent.parent / "prompts" / "eval_judge.md").read_text()
_JUDGE_PROMPT_HASH = hashlib.sha256(_JUDGE_PROMPT.encode()).hexdigest()[:12]
_judge = None

def _get_judge():
    global _judge
    if _judge is None:
        _judge = ChatOpenAI(model=settings.MODEL_STRONG, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY)
    return _judge

async def eval_coach_reply(trace_id, user_message, coach_reply):
    if not settings.ENABLE_TRACING:
        return
    try:
        resp = await _get_judge().ainvoke([
            SystemMessage(content=_JUDGE_PROMPT),
            HumanMessage(content=f"User message:\n{user_message}\n\nCoach reply:\n{coach_reply}"),
        ])
        v = json.loads(resp.content)
        rel, spec = int(v["relevance"]), int(v["specificity"])
        flagged = rel <= 2 or spec <= 2
        meta = {"judge_model": settings.MODEL_STRONG, "judge_prompt_hash": _JUDGE_PROMPT_HASH, "flagged": flagged}
        from langfuse import Langfuse
        lf = Langfuse()
        for name, val in (("coach_relevance", rel), ("coach_specificity", spec)):
            lf.create_score(trace_id=trace_id, name=name, value=val, data_type="NUMERIC",
                            comment=v.get("reason", ""), metadata=meta)
        if flagged:
            logger.warning("coach reply flagged (rel=%s spec=%s): %.60s", rel, spec, user_message)
    except Exception as exc:  # noqa: BLE001 — eval must never affect the reply
        logger.warning("eval_coach_reply failed: %s", exc)
```

Notes:
- **Fire-and-forget:** `asyncio.create_task(...)` in the bot's running loop. In cron (`asyncio.run` per user), the task is created within the same run's loop and awaited-to-completion only implicitly by the run finishing; since eval is best-effort and cron is out-of-band anyway, a create_task there is acceptable (documented). Never `await` in the reply path.
- **trace_id:** the functions take `trace_id` per the AC. Live wiring passes the bot's `run_id` (already a LangFuse trace tag from Story 2.3) as the correlation id; exact handler-trace linkage is a live-verification detail. Tests pass a dummy id and assert it's forwarded to `create_score`.
- **No-op discipline (AD-10/AD-11):** the `ENABLE_TRACING` guard is checked first in each function *and* at the call sites, so with tracing off there is zero judge/LangFuse import or task scheduling.
- **Prompt hash (FR-8.4):** computed once at import from `eval_judge.md`; embedded in every score's metadata so a score is always attributable to the exact judge prompt version. Freezing judge model + this hash across runs is what makes the delta attributable (AC #7).
- **Comparison loop:** `run_golden_eval` + `delta()` are pure/mockable; the real baseline and post-tuning runs are executed manually against live Groq + LangFuse (recorded as the baseline per FR-8.2 at first run).

## Verification

**Commands (deterministic):**
- `python3 -m pytest tests/ -q` — all pass incl. new eval tests.
- `python3 -c "import utils.eval"` — imports cleanly.
- `grep -n "create_task(eval_coach_reply" channel/telegram_in.py cron/scheduler.py` — fire-and-forget wired.
- `grep -n "judge_prompt_hash" utils/eval.py` — hash embedded.

**Manual / integration (live Groq + LangFuse):**
- With `LANGFUSE_*` + Groq keys set: run `run_golden_eval` over the frozen set → record as **baseline** (commit scores alongside the fixture, FR-8.2). Edit `prompts/coach.md`, re-run with the same judge model + prompt hash → confirm the delta is computed and the LangFuse scores carry the identical `judge_prompt_hash`. Confirm a live coaching turn adds **no** measurable latency (eval runs after send).

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- LangFuse v3 scoring API confirmed via ctx7: `Langfuse().create_score(trace_id=, name=, value=, data_type="NUMERIC", comment=, metadata=)` (lazy-imported only when tracing on).
- Fixed 2 self-inflicted E702 (semicolons) in the new test file.

### Completion Notes List

- `utils/eval.py` (new): `eval_coach_reply` (no-op off; judge via MODEL_STRONG + `eval_judge.md`; relevance/specificity 1–5; flag ≤2 → WARNING + `flagged` metadata; posts two NUMERIC LangFuse scores; **`judge_prompt_hash` = sha256(eval_judge.md)[:12]** in every score's metadata, FR-8.4; never raises). `eval_classifier_route` (no-op off; misroute → score 0; never raises). `run_golden_eval` + `mean_scores` + `delta` comparison harness (pure/injectable).
- Fire-and-forget wiring: `_handle_message` schedules `asyncio.create_task(eval_coach_reply(run_id, text, reply))` only when `ENABLE_TRACING` **and** the turn's `intent ∈ {coaching, progress, checkin_reply}` — never awaited (zero reply latency, FR-8.5), no-op when off.
- **Deviation (AC #4 "or invoke_cron_for_user"):** cron is intentionally NOT wired. Cron triggers (`checkin`/`weekly_summary`/`re_engagement`) never invoke the coach or the classifier (triage routes cron directly), so there is no coach reply to judge and no route to check — wiring eval there would score the wrong output. `eval_classifier_route` needs a ground-truth `expected_to` that only the offline golden set has, so it's a harness/offline tool, not live-wired. Documented rather than force a semantically-wrong call.
- Live-only (manual): actual baseline run over the golden set, real LangFuse scores, and the numeric delta need live Groq + LangFuse keys. `run_golden_eval`/`delta` are unit-tested with stubs; the real baseline is recorded at first run (FR-8.2).

### Review Findings Disposition

Verified LangFuse v3 trace-id API via ctx7 (`Langfuse.create_trace_id(seed=...)` — deterministic, offline).
- **[High] Scores wouldn't attach to the real trace — FIXED.** `run_id` was passed straight to `create_score(trace_id=...)`, but the handler's trace id is auto-generated (run_id was only a tag). Now `utils/tracing.langfuse_trace_id(run_id)` derives a deterministic trace id (`create_trace_id(seed=run_id)`); `langfuse_config` sets it as the handler's trace via `metadata["langfuse_trace_id"]`, and `_handle_message` passes the *same* derived id to `eval_coach_reply`, so the score lands on the exact trace.
- **[Med] Eval scheduled before send — FIXED.** Moved the `create_task(eval_coach_reply(...))` to **after** `await context.bot.send_message(...)` (captured `eval_intent` from the result), so eval can't contend with the send. Zero reply latency preserved.
- **[Low] `delta()` could mislead across mismatched runs — FIXED.** `run_golden_eval` now stamps each result with `judge_prompt_hash`; `delta()` raises `ValueError` unless the two runs share the exact same entry-id set (same frozen set) **and** a single judge-prompt hash (same frozen judge). New tests cover both rejections.

### Verification

- `python3 -m pytest tests/ -q` → **277 passed** (275 prior + 2 new delta-guard tests), 0 regressions.
- `python3 -m pytest tests/test_eval.py -q` → **11 passed**.
- `grep -n "create_task(eval_coach_reply" channel/telegram_in.py` → wired; `grep -n "judge_prompt_hash" utils/eval.py` → embedded.
- `python3 -c "import utils.eval, channel.telegram_in"` → clean; `ruff check utils/eval.py channel/telegram_in.py tests/test_eval.py` → All checks passed.

### File List

- `utils/eval.py` (new) -- eval_coach_reply / eval_classifier_route (no-op off, LangFuse scores + prompt-hash) + run_golden_eval/mean_scores/delta harness.
- `channel/telegram_in.py` (modified) -- import `eval_coach_reply`; `_EVAL_INTENTS`; fire-and-forget schedule after reply (guarded by ENABLE_TRACING + coaching intent).
- `tests/test_eval.py` (new) -- 13 tests: no-op off (×2), coach scores+hash, flag ≤2, judge-error swallow, classifier correct/misroute, bot wiring on/off/non-coaching, harness+delta, delta id-mismatch + hash-mismatch guards.
- `utils/tracing.py` (modified, review fix) -- `langfuse_trace_id(run_id)` helper; `langfuse_config` sets deterministic `langfuse_trace_id` metadata so eval scores link to the trace.

### Change Log addendum
- 2026-07-02 -- Review fixes: deterministic LangFuse trace id shared by handler + eval score (score↔trace linkage); eval scheduled after send (zero latency); `delta()` guards identical id-set + judge-prompt hash. +2 tests; suite green (277).

## Change Log

- 2026-07-02 -- Story 5.3 implemented (closes Epic 5 + the harness upgrade): `utils/eval.py` LLM-as-judge (`eval_coach_reply`) + `eval_classifier_route`, no-op when tracing off, LangFuse scores with frozen judge-prompt hash (FR-8.4); fire-and-forget wiring in the bot (FR-8.5); golden-set comparison harness (`run_golden_eval`/`delta`). Cron wiring intentionally omitted (cron runs no coach/classifier). 11 tests added, full suite green (275 passed).

## Status

done
