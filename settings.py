import os

SUPABASE_URL: str = os.environ["SUPABASE_URL"]
SUPABASE_KEY: str = os.environ["SUPABASE_KEY"]
TELEGRAM_BOT_TOKEN: str = os.environ["TELEGRAM_BOT_TOKEN"]

# Groq (OpenAI-compatible)
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
GROQ_BASE_URL: str = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")

MODEL_FAST   = "meta-llama/llama-4-scout-17b-16e-instruct"
MODEL_STRONG = "meta-llama/llama-4-scout-17b-16e-instruct"

# Groq Whisper model for voice-note transcription (reuses GROQ_API_KEY).
WHISPER_MODEL: str = "whisper-large-v3-turbo"

# Deployment environment. "production" activates the persistence guard
# (ensure_production_persistence) so the bot/cron refuse to start without a
# durable checkpointer. Defaults to "development" for local/dev/CI ergonomics.
ENV: str = os.getenv("ENV", "development")

# PostgreSQL direct connection (for persistent LangGraph checkpointing)
DATABASE_URL: str = os.getenv("DATABASE_URL", "")

# LangFuse tracing (Story 2.2). Activated by the public key alone; a strict
# no-op when unset (no network, no latency). Requires langfuse v3+.
LANGFUSE_PUBLIC_KEY: str = os.getenv("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY: str = os.getenv("LANGFUSE_SECRET_KEY", "")
LANGFUSE_HOST: str = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")
ENABLE_TRACING: bool = bool(LANGFUSE_PUBLIC_KEY)

MAX_CONTEXT_MESSAGES: int = int(os.getenv("MAX_CONTEXT_MESSAGES", "10"))

# Parked-flow timeout (Story 3.4): a parked flow (stage=awaiting_*) whose
# pending.created_at is older than this many hours is auto-cleared by triage.
PENDING_TIMEOUT_HOURS: int = int(os.getenv("PENDING_TIMEOUT_HOURS", "24"))

# Embedding provider for semantic memory (Story 3.1). Pinned: Ollama
# nomic-embed-text (768-dim), keyless/zero-cost via its OpenAI-compatible /v1.
# AD-8: EMBED_DIM is FROZEN once the user_memories migration is applied — changing
# it requires a full re-embed data migration of user_memories (and episodic_memory
# in Epic 4), NOT just a settings edit. db/user_memories.sql declares vector(EMBED_DIM).
EMBED_MODEL: str = os.getenv("EMBED_MODEL", "nomic-embed-text")
EMBED_DIM: int = int(os.getenv("EMBED_DIM", "768"))
EMBED_BASE_URL: str = os.getenv("EMBED_BASE_URL", "http://localhost:11434/v1")
