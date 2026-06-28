"""utils/logger.py — central logging setup for FitAgent.

Call setup_logging() once at startup in run.py.
Use log_flow(run_id, step, detail) anywhere to write a human-readable trace line.
"""
import logging
import logging.handlers
from pathlib import Path

# Dedicated logger for the per-request flow trace.
_flow = logging.getLogger("fitloop.flow")

LOG_DIR = Path(__file__).parent.parent / "logs"


def setup_logging(console_level: str = "INFO") -> None:
    """Configure root logger with file + console handlers.

    File  → logs/fitloop.log  (daily rotation, 7-day retention, DEBUG+)
    Console → stderr  (INFO+ by default, clean single-line format)
    """
    LOG_DIR.mkdir(exist_ok=True)
    log_file = LOG_DIR / "fitloop.log"

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    # ── File handler: full detail ────────────────────────────────────────────
    file_handler = logging.handlers.TimedRotatingFileHandler(
        log_file, when="midnight", backupCount=7, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s | %(levelname)-5s | %(name)-30s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))

    # ── Console handler: clean single-line, easy to read while watching ─────
    console_handler = logging.StreamHandler()
    console_handler.setLevel(getattr(logging, console_level.upper(), logging.INFO))
    console_handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s | %(message)s",
        datefmt="%H:%M:%S",
    ))

    # Silence HTTP noise — only warnings and above
    for _noisy in ("httpx", "httpcore", "hpack", "h11", "h2", "urllib3"):
        logging.getLogger(_noisy).setLevel(logging.WARNING)
    # Telegram internals are verbose; keep only warnings
    for _noisy in ("apscheduler", "telegram", "telegram.ext", "telegram.ext._updater"):
        logging.getLogger(_noisy).setLevel(logging.WARNING)

    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(console_handler)

    _flow.info("[startup] Logging ready → %s", log_file)


def log_flow(run_id: str, step: str, detail: str = "") -> None:
    """Emit one flow-trace line with the run_id for easy grep/filtering.

    Example output:
        15:00:01 | [a1b2c3] ▸ CLASSIFY       intent=plan_change
        15:00:02 | [a1b2c3] ▸ PLAN_GEN       shortlisted=3  action=select
    """
    _flow.info("[%s] ▸ %-14s %s", run_id, step, detail)
