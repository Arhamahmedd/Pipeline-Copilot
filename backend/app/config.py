"""Settings and secret handling.

Secrets live only in environment variables (.env). They are never put in
prompts. `secret_values()` exists so the tracer can scrub them from logs.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[1]

SECRET_ENV_NAMES = (
    "GEMINI_API_KEY",
    "LANGFUSE_SECRET_KEY",
    "SF_CONSUMER_KEY",
    "SF_CONSUMER_SECRET",
)


def _thinking(value: str) -> str | None:
    """minimal | low | medium | high, or 'default' to leave the model's own setting."""
    value = value.strip().lower()
    return None if value in ("", "default", "off") else value


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    trace_dir: Path
    gemini_api_key: str | None
    gemini_model: str
    gemini_fallback_model: str | None = None
    gemini_thinking: str | None = "low"

    @classmethod
    def load(cls, root: Path | None = None) -> "Settings":
        root = root or BACKEND_ROOT
        load_dotenv(root / ".env")
        data_dir = Path(os.getenv("PC_DATA_DIR", root / "data"))
        return cls(
            data_dir=data_dir,
            db_path=Path(os.getenv("PC_DB_PATH", data_dir / "approvals.db")),
            trace_dir=Path(os.getenv("PC_TRACE_DIR", root / "traces")),
            gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
            gemini_fallback_model=os.getenv("GEMINI_FALLBACK_MODEL") or None,
            gemini_thinking=_thinking(os.getenv("GEMINI_THINKING", "low")),
        )


def secret_values() -> list[str]:
    """Current secret values (min length 8 to avoid scrubbing common words)."""
    return [v for n in SECRET_ENV_NAMES if (v := os.getenv(n)) and len(v) >= 8]
