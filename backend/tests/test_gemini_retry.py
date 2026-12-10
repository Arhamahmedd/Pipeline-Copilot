from types import SimpleNamespace

import pytest
from google.genai import errors

from app.llm import GeminiLLM, Message


def _err(code):
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "X"}})


def _ok(text="ok"):
    content = SimpleNamespace(parts=[SimpleNamespace(function_call=None, text=text, thought=False)])
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)], usage_metadata=None)


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes, self.models_called = list(outcomes), []
        self.models = SimpleNamespace(generate_content=self._gen)

    def _gen(self, model, contents, config):
        self.models_called.append(model)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def _llm(outcomes, **kw):
    sleeps = []
    client = FakeClient(outcomes)
    llm = GeminiLLM("k", "main", client=client, sleep=sleeps.append, **kw)
    return llm, client, sleeps


def _run(llm):
    return llm.generate("sys", [Message(role="user", text="hi")], [])


def test_retries_503_then_succeeds():
    llm, client, sleeps = _llm([_err(503), _err(503), _ok("done")])
    assert _run(llm).text == "done"
    assert client.models_called == ["main"] * 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0] * 1.2  # backoff grows


def test_gives_up_after_max_attempts():
    llm, client, _ = _llm([_err(503)] * 3, max_attempts=3)
    with pytest.raises(errors.APIError):
        _run(llm)
    assert len(client.models_called) == 3


@pytest.mark.parametrize("code", [400, 403, 404])
def test_non_transient_errors_fail_fast(code):
    llm, client, sleeps = _llm([_err(code)], fallback_model="backup")
    with pytest.raises(errors.APIError):
        _run(llm)
    assert client.models_called == ["main"] and sleeps == []  # no retry, no fallback


def test_fallback_model_used_after_main_exhausted():
    llm, client, _ = _llm([_err(503)] * 2 + [_ok("from backup")], max_attempts=2, fallback_model="backup")
    assert _run(llm).text == "from backup"
    assert client.models_called == ["main", "main", "backup"]


def test_on_retry_reports_each_wait():
    msgs = []
    llm, _, _ = _llm([_err(503), _err(503), _ok()], on_retry=msgs.append)
    _run(llm)
    assert len(msgs) == 2 and "503" in msgs[0] and "retry 1/4" in msgs[0]


def test_thinking_level_is_set_or_left_alone():
    assert GeminiLLM.to_config("s", [], "low").thinking_config.thinking_level.name == "LOW"
    assert GeminiLLM.to_config("s", []).thinking_config is None
