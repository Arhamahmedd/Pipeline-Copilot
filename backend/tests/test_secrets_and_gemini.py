from types import SimpleNamespace

from app.agent import build_system_prompt, run_agent
from app.config import secret_values
from app.llm import GeminiLLM, LLMTurn, Message, ScriptedLLM, ToolCall, ToolResult, ToolSpec
from app.tools import build_tools
from app.tracing import Tracer, redact

KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKE123456"


def test_secret_never_reaches_prompt_or_trace(monkeypatch, ctx, tmp_path, crm):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    tracer = Tracer(tmp_path / "traces", run_id="secret-run")  # picks secrets up from env
    # Worst case: a note in the CRM contains the key and the model echoes it back.
    crm._notes[0].body = f"password dump {KEY}"
    llm = ScriptedLLM([
        ToolCallTurn("get_deal", {"deal_id": crm._notes[0].deal_id}),
        LLMTurn(text=f"The key is {KEY}"),
    ])
    run_agent(llm, ctx, tracer, {}, "Review")

    assert KEY not in tracer.path.read_text()
    assert all(KEY not in e_text for e_text in map(str, tracer.events))
    for system, _ in llm.seen:
        assert KEY not in system  # secrets are never put in the system prompt


def ToolCallTurn(name, args):
    return LLMTurn(tool_calls=[ToolCall(name, args)])


def test_redact_patterns_and_literals():
    assert "[REDACTED]" in redact("Authorization: Bearer abcdef123456")
    assert "supersecret99" not in redact("x supersecret99 y", ["supersecret99"])


def test_secret_values_ignores_short_and_empty(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "short")
    monkeypatch.setenv("SF_CONSUMER_SECRET", "a-long-enough-secret")
    assert secret_values() == ["a-long-enough-secret"]


def test_system_prompt_uses_preferences_only():
    p = build_system_prompt({"max_actions_per_run": 3, "tone": "formal", "sign_off": "Regards"})
    assert "at most 3" in p and "formal" in p and "Regards" in p


# ---- Gemini adapter: pure conversion, no network ---------------------------
def test_gemini_to_config_disables_auto_calling_and_declares_tools():
    cfg = GeminiLLM.to_config("sys", [t.spec for t in build_tools().values()])
    assert cfg.automatic_function_calling.disable is True
    assert len(cfg.tools[0].function_declarations) == 5
    assert cfg.temperature == 0


def test_gemini_to_contents_roundtrip_shapes():
    msgs = [
        Message(role="user", text="hi"),
        Message(role="model", tool_calls=[ToolCall("get_deal", {"deal_id": "D-001"})]),
        Message(role="tool", tool_results=[ToolResult("get_deal", '{"ok":true}')]),
    ]
    contents = GeminiLLM.to_contents(msgs)
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert contents[1].parts[0].function_call.name == "get_deal"
    assert contents[2].parts[0].function_response.name == "get_deal"


def test_gemini_parse_text_and_calls():
    fc = SimpleNamespace(name="list_open_deals", args={"only_at_risk": True})
    content = SimpleNamespace(parts=[SimpleNamespace(function_call=fc, text=None, thought=False)])
    resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=content)],
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidate_token_count=None, candidates_token_count=4),
    )
    turn = GeminiLLM.parse(resp)
    assert turn.tool_calls[0].name == "list_open_deals" and turn.input_tokens == 10 and turn.output_tokens == 4
    assert turn.raw is content  # replayed verbatim next turn (keeps thought signatures)


def test_toolspec_schema_has_no_titles():
    for t in build_tools().values():
        assert "title" not in str(t.spec.schema)
        assert isinstance(t.spec, ToolSpec)
