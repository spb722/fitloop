# PRD Quality Review — FitAgent Harness Upgrade

## Overall verdict

A solid, technically grounded PRD for a solo brownfield upgrade. The real-path discipline and per-FR touched-files lists are genuinely useful. The main gaps are three weasel-word acceptance criteria that could slip at story sign-off, two implicit assumptions that belong alongside the tagged ones, and one numbering discontinuity that will cause confusion when writing stories.

---

## Done-ness clarity — mostly clear, three fixable gaps

### Findings

- **[medium] FR-2.3 fallback spec uses "gracefully"** (§4.2) — "fall back gracefully" is untestable. The acceptance criterion says "the turn completes as an empty-text message" which is testable, but the FR body should match: replace "gracefully" with "set `state['text']` to `''`; must not raise; the turn routes as empty-text." Fix: delete the word "gracefully" from FR-2.3 body.

- **[medium] FR-7.3 loop guardrail is optionally untestable** (§4.3) — "Implement only where the turn is observably slow" leaves the acceptance criterion undefined for story sign-off. Since this is within-phase optional, either (a) remove it from the FR and add as a note, or (b) define a concrete latency threshold (e.g., "if round-trip > 2s in prod traces"). Fix: convert to an informational note rather than a numbered FR, or add a concrete criterion.

- **[low] FR-8.5 "fire-and-forget / async"** (§4.6) — "fire-and-forget" is directionally clear but doesn't specify error handling. If the eval call raises, does it swallow silently or log at WARNING? Fix: add "on exception, log at WARNING; never propagate to caller."

- **[low] FR-8.1 "30–50 representative interactions"** (§4.6) — range is acceptable for curation latitude, not a weasel word per se. Acceptable as-is.

---

## Scope honesty — both tagged assumptions are safe; two implicit ones should be tagged

### Findings

- **[safe] [ASSUMPTION] episode summarization (FR-5.3)** — correct to leave as an assumption. The heuristic fallback and LLM upgrade path are both specified. Safe for architecture; the story just needs to implement the heuristic first and leave the upgrade hook.

- **[safe] [ASSUMPTION] episodic memory retention / no row cap (FR-5.4 / OQ-5)** — safe for MVP. The risk section mentions re-embedding on provider change but doesn't specifically cover row growth. A table scan concern could appear at a few thousand rows per user; acceptable to defer.

- **[medium] Implicit assumption: `AsyncPostgresSaver` context manager lifecycle** — The addendum sketch wraps the checkpointer in `async with`, which means the connection context is tied to `build_graph_async()`. In a long-running Telegram polling process, this is not a "build once" call; the connection pool must stay open for the process lifetime. This is an implementation pattern assumption that isn't flagged but could cause Phase 1 build confusion. Should be tagged: "[ASSUMPTION: graph and checkpointer are built once at startup and held for the process lifetime; not rebuilt per message.]"

- **[medium] Implicit assumption: single Telegram polling process, no horizontal scaling** — `thread_id = chat_id` with `AsyncPostgresSaver` works correctly only if no two processes handle the same `chat_id` concurrently. At the current solo/MVP scale this is fine, but it's an untagged architectural constraint. Should be noted in §8 Risks.

- **[low] Implicit assumption: Supabase free tier supports pgvector + enough vector storage** — FR-4.1 and FR-5.1 both require pgvector and vector columns. Supabase free tier does support pgvector, but the free tier's 500 MB database limit could be reached with dense embeddings at scale. Not a Phase 3 blocker, but worth a one-line note in the dependency table.

---

## Downstream usability — mostly good; one numbering gap, touched-files mostly accurate

### Findings

- **[high] FR numbering is non-contiguous** — The FRs in the document are numbered: FR-1.x (Phase 1), FR-2.x and FR-3.x (Phase 2), FR-4.x (Phase 3 semantic memory), FR-7.x (Phase 3 loop guardrails), FR-5.x (Phase 4), FR-6.x (Phase 3–4 consolidation routing), FR-8.x (Phase 5). The sequence jumps 4→7→5→6→8 — FR-5 and FR-6 appear after FR-7 in the document. When stories are written in document order, FR-7 and FR-5/FR-6 will be referenced out of expected sequence. This causes no functional problem now but will create cross-reference confusion in Jira/Linear tickets. Fix: renumber to FR-1 through FR-8 in document order (or at minimum add a sidebar index mapping FR numbers to phases).

- **[medium] FR-7.2 touched-files list missing `clear_pending` node file** (§4.3) — The FR specifies adding a `clear_pending` node to `graph.py` and updating the triage edge, but `entry/triage.py` is not in the touched-files list for FR-7.2 (it is in the phase 3 table in §6 but not in the FR's own touched-files block). Fix: add `entry/triage.py` to FR-7.2's touched-files.

- **[low] FR-6.x touched files too sparse** (§4.5) — FR-6.1/6.2/6.3 lists only `graph.py`, but FR-6.2 changes the routing condition for `memory_writer` which may also touch the `_should_run_memory_writer` logic. If that function lives in `graph.py` only, the list is correct; but if it's extracted, the list will be wrong. Verify at implementation time.

- **[low] Phase rollout table (§6) and FR touched-files are mostly consistent** but the rollout table omits `entry/triage.py` from Phase 3 changed files (present in FR-7.2 text, missing from the table row). Minor but could cause a missed-file surprise during story breakdown.

---

## Mechanical notes

- FR-3.5 / FR-4.3 / NFR-5 all require updating `.env.example` — the rollout table in §6 lists it only for Phase 2. Phase 3 adds `EMBED_MODEL`, `EMBED_DIM`, `EMBED_BASE_URL`/`OPENAI_API_KEY`, and Phase 5 adds nothing new. The Phase 3 row in the table should list `.env.example` as a changed file.
- The addendum (A2) shows `AsyncPostgresSaver.from_conn_string(...)` used inside `async with`, which conflicts with a long-running process pattern. The sketch is illustrative but should carry a note that the connection pool must not be closed between requests.
- OQ-1 through OQ-3 are marked "Resolved" in §10, which is good hygiene — no stale open questions for architecture to trip on.
- The PRD correctly avoids specifying internal function signatures except where necessary (e.g., `save_memory`, `retrieve_relevant_memories`) — appropriate level of depth for an upgrade PRD feeding stories.
