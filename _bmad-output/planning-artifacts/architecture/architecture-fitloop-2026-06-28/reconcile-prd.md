# Reconciliation — PRD vs ARCHITECTURE-SPINE.md

## Summary
The spine covers the core ADs well, but four PRD constraints have no corresponding AD or convention: NFR-7 (user-data deletion), NFR-3's 200ms counter-metric, the `clear_pending` node's `created_at` stamp requirement in workers, and the Whisper failure-mode behavior (silent empty-text continuation).

## Gaps

- **NFR-7 — User data deletion** — PRD requires on-request `chat_id`-scoped delete from `user_memories` and `episodic_memory`. Spine's AD-4 covers isolation/filtering but says nothing about deletion. Needs a new convention or AD: "each new per-user table must expose a `delete_user_data(chat_id)` function in its `db/` module."

- **NFR-3 — 200ms retrieval counter-metric** — PRD states "embedding retrieval must not degrade median reply time by more than 200ms." AD-9 enforces `top_k` bounds but does not capture the 200ms threshold as a measurable constraint. Should be added as a deferred performance target tied to Phase 3 LangFuse data.

- **FR-5.2 — `created_at` stamp in parked payloads** — PRD explicitly requires every worker that parks a flow to include `"created_at": datetime.now(timezone.utc).isoformat()` in the `pending` payload. The spine maps FR-5 to AD-2/AD-5 but does not state this worker contract. Missing from both the conventions table and the worker-structure convention.

- **FR-2.3 — Whisper failure silent continuation** — PRD requires that a corrupt/empty audio payload logs at WARNING and continues as empty-text (never raises). Spine maps FR-2 to AD-2/AD-3 but AD-3 governs structured output, not error swallowing. The conventions table covers worker exceptions but not entry-node (normalize_input) failure handling.

- **NFR-5 + FR-3.5 — `.env.example` maintenance** — PRD explicitly requires all new keys to be added to `.env.example`. Spine's conventions table says "new keys go in `.env.example`" only under Secrets — correct but implicit. No AD enforces this as a ship-gate check.

## Covered

- NFR-1 (`chat_id` isolation, mandatory RPC `p_chat_id`) → AD-4
- NFR-2 (graceful degradation when env vars absent) → AD-6 (checkpointer fallback), AD-10 (LangFuse no-op), AD-8 (embedding pin)
- NFR-4 (MODEL_STRONG out-of-band only) → AD-11
- NFR-5 (secrets via env) → Conventions table (Secrets row)
- NFR-6 (prompts in `prompts/*.md`) → AD-12
- FR-6.3 (`memory_writer` returns `{}`, never overwrites `reply`) → AD-2 + AD-9
- FR-1.5 (async-only graph invocation) → AD-5
- FR-1 checkpointer lifecycle (per-request vs. process lifetime) → AD-6
- FR-4/FR-7 shared embedding space → AD-8
- FR-8 eval out-of-band, judge asymmetry → AD-11
