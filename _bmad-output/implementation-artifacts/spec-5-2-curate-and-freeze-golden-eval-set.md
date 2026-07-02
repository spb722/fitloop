---
title: 'Story 5.2 — Curate & Freeze Golden Eval Set'
type: 'feature'
created: '2026-07-02'
status: 'done'
baseline_commit: 'e3a8d56'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-5-1-set-model-strong-and-author-judge-prompt.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a developer measuring coach quality,
I want a frozen golden set of representative coach interactions committed as a fixture,
so that baseline and post-tuning runs use byte-identical inputs and the score delta reflects only the prompt change.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 5.3's eval loop needs a fixed set of coach inputs so a baseline run and a post-prompt-change run are comparable. Without a frozen set, score deltas conflate prompt changes with input drift.

**Approach:** Author `tests/fixtures/golden_coach_set.json` — 30–50 representative coach interactions, each with `id`, `user_message`, `profile_snapshot`, and `expected_themes`. Coverage must include at least vague questions, progress questions, and plan-change requests (plus nutrition/training/recovery/motivation for breadth). Wrap in a versioned, frozen structure. Add a test that validates count, required keys, unique ids, and category coverage. No app code changes.

**Deviations (flagged with user, recorded here):**
- **FR-8.1 curation source:** the FR says curate from *Phase 2 LangFuse traces*. Those don't exist yet (no live LangFuse runs). So the set is **hand-authored** to be representative; it can be refreshed/augmented from real traces later as a new versioned block (never by editing frozen entries).
- **FR-8.2 baseline-score-together:** committing the set *with its baseline score output* requires the eval loop (Story 5.3) + live models. Story 5.2 delivers the **frozen fixture**; the baseline-score-committed-together step happens at the first baseline run (post-5.3). Recorded so it isn't lost.

## Boundaries & Constraints

**Always:**
- `tests/fixtures/golden_coach_set.json` with 30–50 entries; each entry has `id`, `user_message`, `profile_snapshot`, `expected_themes` (list of qualitative labels).
- Cover at minimum: vague questions, progress questions, plan-change requests (tag each entry with a `category` for coverage checks + human review).
- `profile_snapshot` is a full profile dict (same shape as `clients.profile`) so the user *context* is held identical across runs — not just the message text.
- Versioned + freeze-aware structure: a top-level `version` and `frozen` flag; the freeze rule (never alter existing entries; add coverage as a new versioned block) documented in the file.
- Unique `id`s; valid JSON.

**Ask First:**
- Changing the entry schema or the freeze convention.

**Never:**
- Do not build eval code (`utils/eval.py`) or run the judge — that is Story 5.3.
- Do not wire the fixture into the live app or tests' hot paths (it's an eval fixture).
- Do not edit frozen entries once committed (append a new versioned block instead).

## I/O & Edge-Case Matrix

| Scenario | State | Expected |
|----------|-------|----------|
| Fixture present | `tests/fixtures/golden_coach_set.json` | valid JSON; `version`, `frozen`, `entries` (30–50) |
| Entry shape | each entry | `id`, `user_message`, `profile_snapshot` (dict), `expected_themes` (non-empty list), `category` |
| Coverage | across entries | includes `vague`, `progress`, `plan_change` categories (≥1 each) |
| Uniqueness | ids | all `id`s unique |
| Freeze | future change | new coverage added as a new versioned block; existing entries untouched |

## Acceptance Criteria

1. **Given** the golden set is curated, **then** it contains **30–50** representative coach interactions covering at minimum vague questions, progress questions, and plan-change requests. *(Hand-authored — see FR-8.1 deviation, since no Phase 2 traces exist yet.)*
2. **Given** the curated set, **when** stored, **then** it lives at `tests/fixtures/golden_coach_set.json`, each entry having `id`, `user_message`, `profile_snapshot`, and `expected_themes` (qualitative labels).
3. **Given** the golden set is finalized, **when** the first baseline run is about to occur, **then** it is frozen — existing entries are never altered; coverage gaps are added as a new versioned block, run separately. *(Encoded via `version`/`frozen` + a documented convention.)*
4. **Given** the freeze requirement, **when** the fixture is committed, **then** `golden_coach_set.json` and its baseline score output are committed together so a future re-run is provably using the same set. *(Baseline score is produced at the first run once Story 5.3's eval loop exists + live models — recorded as a sequencing note; 5.2 commits the frozen set.)*
5. **Given** the `profile_snapshot` in each entry, **when** baseline and post-tuning runs execute, **then** the user context is held identical across both runs — not just the message text.

## Code Map

- `tests/fixtures/golden_coach_set.json` (NEW) — the frozen golden set (wrapper: `version`, `frozen`, `description`, `entries[]`).
- `tests/test_golden_set.py` (NEW) — validates count (30–50), entry schema, unique ids, and category coverage.
- `settings.py`, `utils/eval.py`, app code (DO NOT touch) — 5.2 is data + validation only.

## Tasks & Acceptance

**Execution:**

- [x] **`tests/fixtures/golden_coach_set.json` (new) — curate the set.** Top-level object: `{"version": 1, "frozen": true, "description": "<freeze rule: never edit entries; add coverage as a new versioned block>", "entries": [...]}`. 30–50 entries; each `{id, category, user_message, profile_snapshot, expected_themes}`. Categories cover ≥1 each of `vague`, `progress`, `plan_change`, plus `nutrition`, `training`, `recovery`, `motivation` for breadth. `profile_snapshot` = a realistic profile dict (name, age, sex, weight_kg, height_cm, goal, training_level, training_days, equipment, dietary_pref, target_calories, target_protein_g); vary across a few archetypes. `expected_themes` = 2–4 qualitative labels a strong reply should touch. (AC #1, #2, #3, #5.)
- [x] **`tests/test_golden_set.py` (new).** Load the JSON and assert: (a) `30 <= len(entries) <= 50`; (b) every entry has `id`, `user_message` (non-empty str), `profile_snapshot` (dict), `expected_themes` (non-empty list), `category`; (c) all `id`s unique; (d) coverage: `{"vague", "progress", "plan_change"} ⊆ {categories}`; (e) top-level `version` (int) and `frozen is True`. (AC #1–#3, #5.)

**Acceptance mapping:** AC #1 → count + coverage tests; AC #2 → schema test + file location; AC #3 → `frozen`/`version` + documented rule; AC #4 → sequencing note (baseline score at first run, post-5.3); AC #5 → `profile_snapshot` present per entry (test (b)).

## Design Notes

- **Structure** (wrapper enables versioning/freeze metadata that a bare array can't):
  ```json
  {
    "version": 1,
    "frozen": true,
    "description": "Frozen golden coach eval set. Never edit existing entries; add coverage as a new versioned block and run it separately (FR-8.2).",
    "entries": [
      {"id": "g001", "category": "vague",
       "user_message": "I want to get fit, where do I even start?",
       "profile_snapshot": {"name": "Asha", "age": 29, "sex": "female", "goal": "lose_fat", "training_level": "beginner", "training_days": 3, "equipment": "home_dumbbells", "dietary_pref": "vegetarian", "target_calories": 1800, "target_protein_g": 110},
       "expected_themes": ["start_simple", "consistency", "protein_target"]}
    ]
  }
  ```
- **Categories → the three required + breadth:** `vague` ("where do I start?", "what should I eat?"), `progress` ("am I on track?", "why has the scale stalled?"), `plan_change` ("can we switch to 4 days?", "I want to focus on strength"), plus `nutrition`, `training`, `recovery`, `motivation`.
- **profile_snapshot** mirrors `clients.profile` (see conftest `_active_user_row`) so 5.3 can feed it to the coach exactly as production would (AC #5). Use ~3–4 archetypes (beginner/home, intermediate/gym, cutting, bulking) spread across entries.
- **expected_themes** are for human review + possible future theme-coverage scoring; the 5.1 judge scores relevance/specificity, not theme-matching, so themes don't gate the eval — they document intent.
- **Freeze enforcement** is convention + the `frozen` flag; the test asserts `frozen is True` and stable structure. Actual immutability is a review/PR discipline (documented in `description`).
- No new dependency; JSON is loaded with stdlib `json` in the test.

## Verification

**Commands (deterministic):**
- `python3 -m pytest tests/test_golden_set.py -q` — passes.
- `python3 -m pytest tests/ -q` — full suite green.
- `python3 -c "import json; d=json.load(open('tests/fixtures/golden_coach_set.json')); print(len(d['entries']), 'entries', sorted({e['category'] for e in d['entries']}))"` — 30–50 + categories incl. vague/progress/plan_change.

**Manual:** none (no model calls). Baseline scoring occurs in Story 5.3 against live models.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Fixture built via a deterministic Python builder (4 profile archetypes) to guarantee valid JSON, unique ids, and required category coverage; no app code or dependency touched.

### Completion Notes List

- `tests/fixtures/golden_coach_set.json` (new): `{version:1, frozen:true, description:<freeze rule>, entries:[30]}`. 30 hand-authored entries across 7 categories (vague, progress, plan_change, nutrition, training, recovery, motivation — required three all covered), 4 profile archetypes (beginner/home, intermediate/gym, cutting, bulking). Each entry: `id`, `category`, `user_message`, `profile_snapshot` (full profile dict), `expected_themes` (2–4 labels).
- `description` documents the FREEZE RULE (never edit/remove entries; add coverage as a new versioned block) and the FR-8.2 sequencing (baseline score committed alongside at the first run, Story 5.3).
- Deviations recorded (both flagged with user): FR-8.1 hand-authored (no Phase 2 LangFuse traces exist yet); FR-8.2 baseline-score-together happens at first baseline run once 5.3's eval loop + live models exist.
- Scope respected: no `utils/eval.py`, no judge run, no app wiring.

### Review Findings Disposition

- **[Med] `.env.example` model vars weren't read by `settings.py` — FIXED.** `MODEL_FAST`/`MODEL_STRONG` were string literals while `.env.example` listed them, so a `.env` override was silently ignored (inconsistent with `EMBED_MODEL` etc.). Changed both to `os.getenv("MODEL_FAST"/"MODEL_STRONG", <current default>)` — `.env.example` is now truthful and the fast-tier can migrate via env without a code change. (Reviewer's note that settings still pinned *Maverick* was stale — it was already `gpt-oss-120b` from the 5.1 review fix; the real issue was the missing `os.getenv`.) No behavior change with no env set (defaults = same values); `test_eval_setup` still green.
- Fixture itself: reviewer confirmed no blocking issue (30 entries, frozen, unique ids, profiles, required coverage).

### Verification

- `python3 -m pytest tests/ -q` → **264 passed** (258 prior + 6 new), 0 regressions.
- Env override confirmed: `MODEL_STRONG=custom/judge` now takes effect; defaults unchanged when unset. `ruff check settings.py` → clean.
- `python3 -m pytest tests/test_golden_set.py -q` → **6 passed**.
- Fixture: 30 entries; categories include vague/progress/plan_change; ids unique; `frozen is True`.

### File List

- `tests/fixtures/golden_coach_set.json` (new) -- frozen golden coach eval set (30 entries, versioned).
- `tests/test_golden_set.py` (new) -- 6 tests: JSON/version/frozen, count 30–50, entry schema, unique ids, required-category coverage, profile_snapshot context.
- `settings.py` (modified, review fix) -- `MODEL_FAST`/`MODEL_STRONG` now `os.getenv(..., default)` so `.env.example` overrides apply.

## Change Log

- 2026-07-02 -- Story 5.2 implemented: authored the frozen golden coach eval set (`tests/fixtures/golden_coach_set.json`, 30 entries, versioned + freeze rule) with a validation test. FR-8.1 hand-authored (no live traces) and FR-8.2 baseline-score-together deferred to the first run (5.3) — both recorded. 6 tests added, full suite green (264 passed).

## Status

done
