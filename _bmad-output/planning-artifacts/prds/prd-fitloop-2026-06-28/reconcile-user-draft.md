# Reconciliation — User Draft vs prd.md

## Summary

Overall fidelity is high: all 8 gap-analysis rows, 5 goals, 4 non-goals, 7 NFRs, 5 success metrics, and 5 open questions are present and accurately carried over. Two material items from the original were dropped or diluted.

---

## Gaps found

- **Effort estimates stripped from §6 phased rollout** — The user's original phased rollout table included per-phase effort estimates (e.g. small/medium/large or day-count ranges). The prd.md §6 table has only four columns (Phase, Deliverable, New files, Changed files); the effort column is absent. Suggested fix: restore a fifth column `Effort` with the original estimates, even if expressed as T-shirt sizes (S/M/L).

- **Dependency count expanded without explanation** — The user's input states "List of 6 prerequisites" in §7. The prd.md §7 dependency table has 8 rows (two extra rows were added: a `Phase 3 deployed (same embedding dimension)` row and a `MODEL_STRONG set` row). The additions are substantively correct and useful, but the expansion was silent. No action needed on content; flag it so the owner knows the count changed and can verify nothing was doubled-up or duplicated.

- **FR numbering gap not explained** — The user input mentions "Full FR sections 4.1–4.8." The prd.md organises requirements under §4.1 through §4.6 (six subsections), with FR tags FR-1 through FR-8 scattered inside them. There is no standalone subsection §4.7 or §4.8. The coverage maps correctly (FR-7 is inside §4.3, FR-8 inside §4.6), but a reader looking for "sections 4.7 and 4.8" will not find them. Suggested fix: add a one-line cross-reference note inside §4 ("FR-7 loop guardrails are in §4.3; FR-8 eval prerequisites are in §4.5–4.6") or renumber subsections to match the FR tags.

---

## No-action items

- **Risk: Postgres checkpointer migration losing in-flight RAM state** — Present in prd.md §8 with adequate treatment: impact identified as "one-time reset of parked flows," mitigation is "deploy during low traffic; in-flight RAM state is already lost on every restart today." No gap.
- **8-row gap analysis** — All 8 harness concepts (checkpointing, voice, observability, semantic memory, episodic memory, memory consolidation, loop guardrails, eval) are present in prd.md §3.
- **Reality vs. documentation divergences (§1.1)** — Both divergences (LLM provider, playbook file references) are faithfully reproduced.
- **Non-goals** — All four non-goals are present and unaltered.
- **Technical detail moved to addendum.md** — Code sketches (AsyncPostgresSaver pattern, LangFuse handler, Whisper API call, eval golden set curation, rejected alternatives) were correctly placed in addendum.md rather than the PRD, keeping the PRD requirement-focused.
