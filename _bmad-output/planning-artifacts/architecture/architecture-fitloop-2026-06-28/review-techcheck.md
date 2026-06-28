# Technology Reality-Check Review

**Reviewed:** ARCHITECTURE-SPINE.md  
**Date:** 2026-06-28  
**Reviewer:** automated tech-check

---

## Verdict

All five technology claims are **accurate and current** as of mid-2026; no corrections required to the spine.

---

## Findings

### 1. `langgraph-checkpoint-postgres` + `AsyncPostgresSaver` — CONFIRMED

- Package exists on PyPI and is actively maintained (latest release May 12, 2026).
- Import path `from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver` is correct.
- The spine's AD-6 lifecycle pattern (pool-held for bot, `from_conn_string` for cron) matches LangGraph's own guidance.
- **One implementation note:** when constructing `AsyncConnectionPool` for the checkpointer, pass `kwargs={"autocommit": True}` — required because `CREATE INDEX CONCURRENTLY` cannot run inside a transaction block. This is not called out in the spine but is a setup detail, not an architecture concern.

### 2. `psycopg[binary,pool]` — CONFIRMED

- Correct extras syntax for Psycopg 3 async pool support.
- `psycopg_pool.AsyncConnectionPool` is the right class; current psycopg docs are at v3.3.5.
- No breaking changes affecting the spine's usage pattern.

### 3. `langfuse.langchain.CallbackHandler` — CONFIRMED (was a breaking change in v3, now stable)

- In Langfuse v2, the import was `from langfuse.callback import CallbackHandler`.
- Since Langfuse v3.0.1 the correct path is `from langfuse.langchain import CallbackHandler`.
- The spine uses `langfuse.langchain.CallbackHandler`, which is **correct for v3**.
- Implementers upgrading from an existing v2 install must update the import; this is documented in the Langfuse v2→v3 migration guide.

### 4. `groq` Python package — `audio.transcriptions.create()` — CONFIRMED

- The official `groq` Python SDK (`pypi: groq`) exposes `client.audio.transcriptions.create(model=..., file=...)`.
- Groq hosts Whisper Large v3 and Whisper Large v3 Turbo; the API is OpenAI-compatible.
- No discrepancy with what the spine implies for Phase 2 voice input.

### 5. "(existing)" stack entries — NO BREAKING CONCERNS FOUND

- `LangGraph`, `langchain-openai`, `langchain-core`, `supabase-py`, `python-telegram-bot` are all marked "(existing; pin at implementation)".
- No specific versions are stated, so no version claim to falsify.
- Standard advice: pin exact versions in `requirements.txt` / `pyproject.toml` at implementation time; do not leave them unpinned in production.

---

## Sources

- [langgraph-checkpoint-postgres · PyPI](https://pypi.org/project/langgraph-checkpoint-postgres/)
- [AsyncPostgresSaver reference](https://reference.langchain.com/python/langgraph.checkpoint.postgres/aio/AsyncPostgresSaver)
- [psycopg connection pool docs](https://www.psycopg.org/psycopg3/docs/advanced/pool.html)
- [LangFuse breaking change issue #7323](https://github.com/langfuse/langfuse/issues/7323)
- [LangFuse Python v2→v3 upgrade path](https://langfuse.com/docs/observability/sdk/python/upgrade-path)
- [Groq Speech-to-Text docs](https://console.groq.com/docs/speech-to-text)
- [groq-python SDK on PyPI](https://pypi.org/project/groq/)
