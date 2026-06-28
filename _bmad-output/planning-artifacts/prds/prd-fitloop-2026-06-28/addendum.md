# Addendum — FitAgent Harness Upgrade

*Technical depth, options-considered context, and implementation patterns that earned a place in the record but don't belong in the PRD itself.*

---

## A1. Embedding Provider Options

Two concrete options for FR-4.3. Pin one in `settings.py` before Phase 3.

| Option | Model | Dimension | Cost | Notes |
|---|---|---|---|---|
| OpenAI cloud | `text-embedding-3-small` | 1536 (or 512 via `dimensions` param) | ~$0.02/1M tokens | Battle-tested on Supabase pgvector; effectively free at FitAgent scale |
| Ollama local | `nomic-embed-text` | 768 | Free | Good for local dev; requires Ollama running locally; not suitable for production unless self-hosted |

The Supabase `match_user_memories` RPC must be created with the matching dimension in its argument type. Changing provider mid-flight requires re-embedding all stored rows.

---

## A2. AsyncPostgresSaver — Connection Pattern

```python
# graph.py (sketch — adapt to actual async entry point)
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

async def build_graph_async():
    async with AsyncPostgresSaver.from_conn_string(settings.DATABASE_URL) as checkpointer:
        await checkpointer.setup()  # idempotent
        graph = builder.compile(checkpointer=checkpointer, store=store)
        return graph
```

If `telegram_in.py` uses synchronous polling (e.g. `python-telegram-bot` `Application.run_polling()`), wrap graph invocation with `asyncio.run(graph.ainvoke(...))` or run the bot loop inside an `asyncio` event loop so `ainvoke` can be awaited natively.

---

## A3. LangFuse CallbackHandler Pattern

```python
# utils/tracing.py (sketch)
from langfuse.langchain import CallbackHandler

def make_langfuse_handler(chat_id: str, run_id: str):
    if not settings.ENABLE_TRACING:
        return None
    return CallbackHandler(
        public_key=settings.LANGFUSE_PUBLIC_KEY,
        secret_key=settings.LANGFUSE_SECRET_KEY,
        host=settings.LANGFUSE_HOST,
        session_id=chat_id,
        user_id=chat_id,
        tags=[run_id],
    )
```

The handler is passed per-invocation:
```python
config = {
    "callbacks": [handler] if handler else [],
    "configurable": {"thread_id": chat_id},
}
await graph.ainvoke(state, config=config)
```

---

## A4. Groq Whisper API Pattern

```python
from groq import Groq
import base64, io

client = Groq(api_key=settings.GROQ_API_KEY)

def transcribe_audio(audio_b64: str) -> str:
    audio_bytes = base64.b64decode(audio_b64)
    transcription = client.audio.transcriptions.create(
        model="whisper-large-v3-turbo",
        file=("audio.ogg", io.BytesIO(audio_bytes), "audio/ogg"),
        response_format="text",
    )
    return transcription  # plain string when response_format="text"
```

The Groq audio endpoint is fully OpenAI-compatible; the same call shape works with `openai.OpenAI(base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY)`.

---

## A5. Eval Golden Set — Curation Guidance

The 30–50 golden entries should be drawn from Phase 2 LangFuse traces, covering:
- **Vague / open questions** (e.g. "what should I eat today?")
- **Progress questions** (e.g. "am I on track for my goal?")
- **Plan-change requests** (e.g. "I want to add a fourth training day")

Each entry in `tests/fixtures/golden_coach_set.json`:
```json
{
  "id": "gc-001",
  "user_message": "...",
  "profile_snapshot": { ... },
  "expected_themes": ["personalized_to_goal", "actionable", "no_generic_advice"]
}
```

`expected_themes` are qualitative labels used to prompt the judge, not verbatim answer checks. The judge scores whether the reply satisfies those themes.

**Freeze discipline:** Once baseline is recorded, do not alter existing entries. Add new entries in a versioned block if coverage gaps are found — run both old and new blocks separately.

---

## A6. Rejected Alternatives

**Why not a general fitness-facts RAG corpus?** The harness upgrade focuses on per-user personalization, not factual retrieval. A curated knowledge base raises maintenance, cost, and accuracy concerns that outweigh the benefit at current scale. Left for future scope.

**Why not upgrade to a multi-agent supervisor now?** The flat router→workers graph is working and simple to reason about. The harness gaps (durability, memory, observability) don't require hierarchy to close. Revisit if a worker needs to call other workers.

**Why keep the one-per-type memory upsert?** It prevents memory sprawl (a user who changes their preference gets one current entry, not a growing list). The tradeoff is that nuance within a type is lost. Acceptable at current scale; episodic memory handles the "what actually happened" dimension.
