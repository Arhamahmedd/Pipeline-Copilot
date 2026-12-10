"""Run tracing with secret redaction.

Every model call and tool call becomes one JSON line in traces/<run_id>.jsonl.
Redaction runs on the serialised line, so a secret cannot slip into a log
whatever field it appears in. A Langfuse exporter plugs in at `_emit` later.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
import time
import uuid
from pathlib import Path
from typing import Any

from .config import secret_values

_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),       # Google API keys
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),        # generic secret keys
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{8,}", re.I),
]
REDACTED = "[REDACTED]"


def redact(text: str, secrets: list[str] | None = None) -> str:
    for s in sorted(secrets or [], key=len, reverse=True):
        text = text.replace(s, REDACTED)
    for p in _PATTERNS:
        text = p.sub(REDACTED, text)
    return text


class Tracer:
    def __init__(
        self,
        trace_dir: Path,
        run_id: str | None = None,
        secrets: list[str] | None = None,
        echo: Callable[[str], None] | None = None,
    ):
        self.run_id = run_id or f"run-{uuid.uuid4().hex[:8]}"
        self.dir = Path(trace_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"{self.run_id}.jsonl"
        self._secrets = secrets if secrets is not None else secret_values()
        self.events: list[dict[str, Any]] = []
        self._t0 = time.monotonic()
        self._echo = echo

    def event(self, kind: str, name: str, **data: Any) -> None:
        rec = {"t": round(time.monotonic() - self._t0, 3), "kind": kind, "name": name, **data}
        line = redact(json.dumps(rec, default=str, ensure_ascii=False), self._secrets)
        self.events.append(json.loads(line))  # keep the redacted version in memory too
        self._emit(line)
        if self._echo:
            self._echo(redact(self._one_line(rec), self._secrets))

    @staticmethod
    def _one_line(rec: dict[str, Any]) -> str:
        kind, name = rec["kind"], rec["name"]
        if kind == "llm":
            calls = ",".join(rec.get("tool_calls") or []) or "final answer"
            return f"[{rec['t']:>5}s] model step {rec.get('step')}: {calls}"
        if kind == "tool":
            return f"[{rec['t']:>5}s] tool {name}" + (f"  !! {rec['error']}" if rec.get("error") else "")
        return f"[{rec['t']:>5}s] {kind} {name}"

    def _emit(self, line: str) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def summary(self) -> dict[str, Any]:
        llm = [e for e in self.events if e["kind"] == "llm"]
        tools = [e for e in self.events if e["kind"] == "tool"]
        return {
            "run_id": self.run_id,
            "llm_calls": len(llm),
            "tool_calls": len(tools),
            "tool_errors": sum(1 for e in tools if e.get("error")),
            "input_tokens": sum(e.get("input_tokens", 0) for e in llm),
            "output_tokens": sum(e.get("output_tokens", 0) for e in llm),
            "seconds": round(time.monotonic() - self._t0, 2),
        }
