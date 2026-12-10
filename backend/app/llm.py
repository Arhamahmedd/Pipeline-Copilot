"""Model layer. The agent only knows the small `LLM` interface below, so the
Gemini adapter can be swapped (or later ported to LangGraph) without touching
the agent, tools or policy."""
from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]


@dataclass
class ToolResult:
    name: str
    content: str


@dataclass
class Message:
    role: Literal["user", "model", "tool"]
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    raw: Any = None  # provider-native content, replayed as-is (keeps Gemini thought signatures)


@dataclass
class LLMTurn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(Protocol):
    def generate(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> LLMTurn: ...


def _clean_schema(node: Any) -> Any:
    """Drop Pydantic's noisy 'title' keys; keep the real schema."""
    if isinstance(node, dict):
        return {k: _clean_schema(v) for k, v in node.items() if k != "title"}
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node


class GeminiLLM:
    """Gemini via google-genai with MANUAL tool execution (automatic calling is
    disabled so our policy layer sees every call)."""

    RETRYABLE_STATUS = {429, 500, 502, 503, 504}

    def __init__(
        self,
        api_key: str,
        model: str,
        client: Any = None,
        fallback_model: str | None = None,
        max_attempts: int = 5,
        base_delay: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
        on_retry: Callable[[str], None] | None = None,
        timeout_s: float = 60.0,
        thinking_level: str | None = None,
    ):
        from google import genai  # imported lazily so tests run without a key

        self.model = model
        self.fallback_model = fallback_model
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self._sleep = sleep
        self._on_retry = on_retry or (lambda msg: None)
        self.thinking_level = thinking_level
        if client is None:
            from google.genai import types

            # One owner for retries (this class). attempts=1 switches off the SDK's silent retries;
            # the timeout stops a hung connection from blocking forever.
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=int(timeout_s * 1000), retry_options=types.HttpRetryOptions(attempts=1)
                ),
            )
        self.client = client

    # -- pure conversion helpers (unit-tested offline) ----------------------
    @staticmethod
    def to_contents(messages: list[Message]) -> list[Any]:
        from google.genai import types

        out: list[Any] = []
        for m in messages:
            if m.role == "user":
                out.append(types.Content(role="user", parts=[types.Part.from_text(text=m.text)]))
            elif m.role == "model":
                if m.raw is not None:
                    out.append(m.raw)
                else:
                    parts = [types.Part.from_text(text=m.text)] if m.text else []
                    parts += [types.Part.from_function_call(name=c.name, args=c.args) for c in m.tool_calls]
                    out.append(types.Content(role="model", parts=parts))
            else:  # tool results go back as a user turn
                parts = [
                    types.Part.from_function_response(name=r.name, response={"result": r.content})
                    for r in m.tool_results
                ]
                out.append(types.Content(role="user", parts=parts))
        return out

    @staticmethod
    def to_config(system: str, tools: list[ToolSpec], thinking_level: str | None = None) -> Any:
        from google.genai import types

        decls = [
            types.FunctionDeclaration(
                name=t.name, description=t.description, parameters_json_schema=_clean_schema(t.schema)
            )
            for t in tools
        ]
        return types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=decls)] if decls else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0,
            thinking_config=(
                types.ThinkingConfig(thinking_level=thinking_level.upper()) if thinking_level else None
            ),
        )

    @staticmethod
    def parse(response: Any) -> LLMTurn:
        content = response.candidates[0].content
        text_parts, calls = [], []
        for p in content.parts or []:
            if getattr(p, "function_call", None):
                calls.append(ToolCall(p.function_call.name, dict(p.function_call.args or {})))
            elif getattr(p, "text", None) and not getattr(p, "thought", False):
                text_parts.append(p.text)
        usage = getattr(response, "usage_metadata", None)
        return LLMTurn(
            text="".join(text_parts),
            tool_calls=calls,
            raw=content,
            input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
            output_tokens=getattr(usage, "candidates_token_count", 0) or 0,
        )

    def _is_retryable(self, exc: Exception) -> bool:
        return getattr(exc, "code", None) in self.RETRYABLE_STATUS

    def _call(self, model: str, contents: Any, config: Any) -> Any:
        """Retry transient errors (503 overload, 429 rate limit) with exponential backoff + jitter.
        Anything else (bad key, bad request, unknown model) fails immediately."""
        from google.genai import errors

        for attempt in range(1, self.max_attempts + 1):
            try:
                return self.client.models.generate_content(model=model, contents=contents, config=config)
            except errors.APIError as e:
                if not self._is_retryable(e) or attempt == self.max_attempts:
                    raise
                delay = self.base_delay * 2 ** (attempt - 1) * random.uniform(0.75, 1.25)
                self._on_retry(f"{model}: error {getattr(e, 'code', '?')}, retry {attempt}/{self.max_attempts - 1} in {delay:.0f}s")
                self._sleep(delay)

    def generate(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> LLMTurn:
        from google.genai import errors

        contents, config = self.to_contents(messages), self.to_config(system, tools, self.thinking_level)
        try:
            response = self._call(self.model, contents, config)
        except errors.APIError as e:
            if not (self.fallback_model and self._is_retryable(e)):
                raise
            response = self._call(self.fallback_model, contents, config)  # last resort
        return self.parse(response)


class ScriptedLLM:
    """Deterministic fake used by tests: replays a script of turns (or callables
    that build a turn from the messages seen so far). Records every prompt."""

    def __init__(self, script: list[LLMTurn | Callable[[list[Message]], LLMTurn]]):
        self.script = list(script)
        self.seen: list[tuple[str, list[Message]]] = []

    def generate(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> LLMTurn:
        self.seen.append((system, list(messages)))
        step = self.script.pop(0) if self.script else LLMTurn(text="(script exhausted)")
        return step(messages) if callable(step) else step
