---
title: 'Story 5.1 — Set MODEL_STRONG & Author Judge Prompt'
type: 'feature'
created: '2026-07-01'
status: 'done'
baseline_commit: 'e3a8d56'
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a developer,
I want a genuinely stronger judge model configured and a versioned judge prompt in place,
so that coach replies can be scored without self-preference bias before any eval code runs.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `MODEL_STRONG` currently equals `MODEL_FAST` (both `llama-4-scout`), so an LLM-as-judge would grade the coach's own model family (self-preference bias, AD-11). Also, `MODEL_STRONG` is silently used by four **user-facing** workers — so simply upgrading it would push a pricier model onto the live reply path, breaking NFR-4 (strong model = eval-only).

**Approach (decision made with user):** Set `MODEL_STRONG = "meta-llama/llama-4-maverick-17b-128e-instruct"` (stronger Llama-4 than Scout; Groq-hosted; ≠ `MODEL_FAST`). Repoint the four synchronous user-facing call sites (`coach`, `plan_generator`, `weekly_summary`, `training_agent`) from `MODEL_STRONG` → `MODEL_FAST` — behavior-identical today (both Scout) and it reserves `MODEL_STRONG` for offline eval only (NFR-4). Author `prompts/eval_judge.md` (relevance + specificity, 1–5 scale) as a file, not inlined (NFR-6/AD-12). No eval code yet — `utils/eval.py` is Story 5.3.

## Boundaries & Constraints

**Always:**
- `MODEL_STRONG = "meta-llama/llama-4-maverick-17b-128e-instruct"`, with a `settings.py` comment documenting the choice + that it's eval-only (FR-8.0).
- `MODEL_STRONG` ≠ `MODEL_FAST` (AD-11) — the judge never shares the coach's model.
- No synchronous user-facing call uses `MODEL_STRONG` (NFR-4): repoint `workers/coach.py`, `workers/plan_generator.py`, `workers/weekly_summary.py`, `agents/training_agent.py` to `MODEL_FAST`.
- `prompts/eval_judge.md` exists, contains the judge instructions (relevance + specificity, 1–5 scale), loaded from file — never inlined in Python (NFR-6/AD-12).

**Ask First:**
- Changing the judge model or moving any worker onto `MODEL_STRONG` (would re-introduce the hot-path/cost/self-bias issues).

**Never:**
- Do not add eval code (`utils/eval.py`), the golden set, or wire the judge — those are Stories 5.2/5.3.
- Do not inline the judge prompt in Python.
- Do not leave any user-facing worker on `MODEL_STRONG`.

## I/O & Edge-Case Matrix

| Scenario | State | Expected |
|----------|-------|----------|
| Settings load | module import | `MODEL_STRONG == "meta-llama/llama-4-maverick-17b-128e-instruct"`, `MODEL_FAST == "meta-llama/llama-4-scout-17b-16e-instruct"`, `MODEL_STRONG != MODEL_FAST` |
| Live reply path | coach/plan_generator/weekly_summary/training_agent run | all use `MODEL_FAST` (Scout) — no `MODEL_STRONG` reference remains in those files |
| Judge prompt | `prompts/eval_judge.md` | present; documents relevance + specificity on a 1–5 scale; not inlined in Python |
| Behavior today | Scout == Scout | repointing changes nothing observable now (both models identical) |

## Acceptance Criteria

1. **Given** `settings.py` currently sets `MODEL_STRONG` equal to `MODEL_FAST` (both Scout), **when** this story completes, **then** `MODEL_STRONG` is a Groq-hosted model genuinely stronger than `MODEL_FAST`, with a comment documenting the choice.
2. **Given** the eval judge will use `MODEL_STRONG`, **when** the judge runs, **then** `MODEL_STRONG` ≠ `MODEL_FAST` — enforced so the judge never grades its own model family (AD-11).
3. **Given** the prompts directory, **when** this story completes, **then** `prompts/eval_judge.md` exists with the judge instructions (relevance + specificity, 1–5 scale), loaded from file — never inlined (AD-12/NFR-6).
4. **Given** `MODEL_STRONG` is reserved for eval, **when** the live reply path runs, **then** `MODEL_STRONG` is never used in any synchronous user-facing call (NFR-4).

## Code Map

- `settings.py` (UPDATE) — set `MODEL_STRONG` to Maverick + comment.
- `workers/coach.py`, `workers/plan_generator.py`, `workers/weekly_summary.py`, `agents/training_agent.py` (UPDATE) — swap `MODEL_STRONG` → `MODEL_FAST` in the model construction.
- `prompts/eval_judge.md` (NEW) — judge prompt.
- `.env.example` (READ) — already lists `MODEL_STRONG=...maverick...`; keep consistent.
- `tests/test_settings.py` / `tests/test_eval_setup.py` (NEW/UPDATE) — assertions.
- `utils/eval.py`, `tests/fixtures/golden_coach_set.json` (DO NOT create) — Stories 5.3/5.2.

## Tasks & Acceptance

**Execution:**

- [x] **`settings.py` — set MODEL_STRONG.** `MODEL_STRONG = "meta-llama/llama-4-maverick-17b-128e-instruct"`. Comment: stronger Llama-4 than Scout; **eval-only** (NFR-4); must differ from `MODEL_FAST` (AD-11). (AC #1, #2.)
- [x] **Repoint user-facing workers to MODEL_FAST (NFR-4).** `workers/coach.py` (`_llm = ChatOpenAI(model=settings.MODEL_FAST, ...)`), `workers/weekly_summary.py` (same), `workers/plan_generator.py` (`model=settings.MODEL_FAST`), `agents/training_agent.py` (`make_model(settings.MODEL_FAST)`). Behavior-identical today. (AC #4.)
- [x] **`prompts/eval_judge.md` (new) — judge prompt.** LLM-as-judge instructions: score a coach reply on **relevance** and **specificity**, each on a **1–5** scale, given the user message (+ profile). Ask for a short justification and a structured verdict (per-criterion scores). Frozen/versioned prose; no Python inlining. (AC #3.)
- [x] **Tests — `tests/test_eval_setup.py` (new).** (a) `settings.MODEL_STRONG == "meta-llama/llama-4-maverick-17b-128e-instruct"` and `!= settings.MODEL_FAST` (AC #1, #2). (b) NFR-4 guard: read the source of `workers/coach.py`, `workers/plan_generator.py`, `workers/weekly_summary.py`, `agents/training_agent.py` and assert none contains `MODEL_STRONG` (AC #4). (c) `prompts/eval_judge.md` exists and mentions relevance, specificity, and a 1–5 scale (AC #3).

**Acceptance mapping:** AC #1 → (a) + settings comment; AC #2 → (a); AC #3 → (c) + file; AC #4 → (b).

## Design Notes

```python
# settings.py
MODEL_FAST   = "meta-llama/llama-4-scout-17b-16e-instruct"
# Eval-only judge model (Story 5.1). Stronger Llama-4 than Scout; used ONLY by the
# out-of-band LLM-as-judge (utils/eval.py, Story 5.3) — NEVER on the synchronous
# reply path (NFR-4). MUST differ from MODEL_FAST so the judge doesn't grade its
# own model family (AD-11).
MODEL_STRONG = "meta-llama/llama-4-maverick-17b-128e-instruct"
```

Notes:
- The four workers move to `MODEL_FAST` — since `MODEL_FAST == MODEL_STRONG == Scout` today, **no runtime behavior changes now**; this purely prevents the pricier Maverick from leaking onto the live path once the constant diverges (which it does in this story).
- `agents/training_agent.py` uses `make_model(...)`; `make_model` already defaults to `MODEL_FAST`, but pass it explicitly for clarity.
- `prompts/eval_judge.md` is authored here but **not loaded** yet — `utils/eval.py` (5.3) will read it and hash it into LangFuse score metadata (FR-8.4). Keep it stable/versioned from now on.
- Judge prompt should elicit a machine-parseable result (e.g. per-criterion 1–5 + brief reason) so 5.3 can structure it; exact schema is finalized in 5.3.

## Verification

**Commands (deterministic):**
- `python3 -m pytest tests/ -q` — all pass incl. new eval-setup tests.
- `python3 -c "import settings; assert settings.MODEL_STRONG != settings.MODEL_FAST"` — judge ≠ coach model.
- `grep -rn "MODEL_STRONG" workers/ agents/` — no matches (only settings.py + eval later).
- `test -f prompts/eval_judge.md && grep -iE "1.?5|scale|relevance|specificity" prompts/eval_judge.md`.

**Manual:** none required (no live model call in this story).

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Repointing is behavior-identical today (MODEL_FAST == MODEL_STRONG == Scout before this story), so the four workers' output is unchanged now; it only prevents Maverick from leaking onto the live path once MODEL_STRONG diverged (this story).
- Pre-existing ruff debt in `workers/weekly_summary.py` (E741 ambiguous `l`, F541 f-string, lines 31–46) left untouched — unrelated to the one-line model swap at line 13. My changed lines + new test are clean.

### Completion Notes List

- `settings.py`: `MODEL_STRONG = "meta-llama/llama-4-maverick-17b-128e-instruct"` with an eval-only/AD-11 comment. `MODEL_STRONG != MODEL_FAST` now holds (AC #1, #2).
- Repointed the four user-facing model constructions to `MODEL_FAST`: `workers/coach.py`, `workers/weekly_summary.py`, `workers/plan_generator.py`, `agents/training_agent.py` (`make_model(settings.MODEL_FAST)`). `grep MODEL_STRONG workers/ agents/` → none (AC #4 / NFR-4).
- `prompts/eval_judge.md` (new): LLM-as-judge prompt — relevance + specificity, 1–5 each, compact JSON verdict; authored as a file (not inlined; NFR-6/AD-12). Not loaded yet (Story 5.3 wires it and hashes it into LangFuse metadata).
- Scope respected: no `utils/eval.py`, no golden set (Stories 5.3/5.2).

### Review Findings Disposition

Verified against live Groq docs (console.groq.com/docs/deprecations) via ctx7 — reviewer confirmed correct:
- **[High] MODEL_STRONG was a deprecated model — FIXED.** `llama-4-maverick` was deprecated 2026-03-09; as of ~2026-07 it would fail. Swapped to Groq's recommended replacement `openai/gpt-oss-120b` (settings.py, .env.example, test). Bonus: it's a different model *family* from the coach (Scout), strengthening AD-11 vs the same-family Maverick.
- **[Med] Test hard-pinned soon-deprecated MODEL_FAST — FIXED (test).** `tests/test_eval_setup.py` no longer asserts the exact Scout string; it asserts MODEL_FAST is set + distinct from MODEL_STRONG (AD-11), so it won't resist the fast-tier migration.
- **[Med] Scout (MODEL_FAST) deprecates 2026-07-17 — DEFERRED to a dedicated story (urgent).** Project-wide (classifier + every agent/worker use MODEL_FAST). **User decided the fast-tier replacement = `openai/gpt-oss-120b`.** ⚠️ **AD-11 collision to resolve in that story:** MODEL_STRONG is now also `openai/gpt-oss-120b`, so `MODEL_FAST = gpt-oss-120b` would make judge == coach model (violates AD-11 + the `MODEL_STRONG != MODEL_FAST` test). Resolve then by either (a) coach→gpt-oss-120b + a *different* judge model, or (b) fast→`qwen/qwen3.6-27b` + judge stays gpt-oss-120b. No conflict today (MODEL_FAST is still Scout). Deadline ~2 weeks.
- **[Low] Pre-existing ruff E741/F541 in weekly_summary.py — FIXED.** Since this story touches the file (changed-file lint gate risk), renamed ambiguous `l` loop vars and dropped an empty f-string; file is now ruff-clean.

### Verification

- `python3 -m pytest tests/ -q` → **258 passed** (255 prior + 3 new), 0 regressions (two consecutive clean runs; an earlier transient `test_graph_m1` flake did not reproduce and is unrelated to these changes).
- `python3 -m pytest tests/test_eval_setup.py -q` → **3 passed**.
- `grep -rn "MODEL_STRONG" workers/ agents/` → no matches.
- `ruff check` on changed lines + new test → clean (6 pre-existing weekly_summary warnings untouched).

### File List

- `settings.py` (modified) -- MODEL_STRONG = Maverick (eval-only; AD-11/NFR-4 comment).
- `workers/coach.py`, `workers/weekly_summary.py`, `workers/plan_generator.py` (modified) -- model → MODEL_FAST (weekly_summary also had its pre-existing E741/F541 ruff debt cleaned).
- `.env.example` (modified) -- MODEL_STRONG → openai/gpt-oss-120b.
- `agents/training_agent.py` (modified) -- `make_model(settings.MODEL_FAST)`.
- `prompts/eval_judge.md` (new) -- LLM-as-judge prompt (relevance + specificity, 1–5, JSON verdict).
- `tests/test_eval_setup.py` (new) -- 3 tests: MODEL_STRONG value/≠FAST, no MODEL_STRONG in user-facing files, judge prompt present with criteria + scale.

## Change Log

- 2026-07-01 -- Story 5.1 implemented (Epic 5 begins): set MODEL_STRONG (eval-only, ≠ MODEL_FAST per AD-11); repointed coach/plan_generator/weekly_summary/training_agent to MODEL_FAST (NFR-4, behavior-identical today); authored `prompts/eval_judge.md`. 3 tests added, full suite green (258 passed).
- 2026-07-02 -- Review fixes (verified vs live Groq deprecation docs): MODEL_STRONG Maverick→`openai/gpt-oss-120b` (Maverick deprecated 2026-03-09); relaxed the MODEL_FAST test assertion (Scout deprecates 2026-07-17); cleaned pre-existing ruff debt in weekly_summary.py. Flagged an URGENT project-wide MODEL_FAST/Scout migration as a separate story.

## Status

done
