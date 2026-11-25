import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


def adapter(runtime):
    path = Path(__file__).parents[1] / "scripts/voice_continuation.py"
    spec = importlib.util.spec_from_file_location("voice_continuation", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.BreezeContinuation(object(), factory=lambda _: runtime)


class Runtime:
    def __init__(self):
        self.calls = []

    def new_session(self, turn, inputs):
        state = SimpleNamespace(chunk_index=0, closed=False)
        self.calls.append(("new", turn, inputs, state))
        return state

    def iter_start(self, state, inputs, **kw):
        self.calls.append(("start", state, inputs, kw))
        yield "audio"
        state.chunk_index += 1

    def iter_continue(self, state, text, **kw):
        self.calls.append(("continue", state, text, kw))
        yield "audio"
        state.chunk_index += 1

    def close(self, state):
        state.closed = True
        self.calls.append(("close", state))


def test_same_answer_appends_to_state_and_new_answer_isolated():
    runtime = Runtime()
    voice = adapter(runtime)
    assert list(voice.stream("a", "第一句", {"first": True}, 42)) == ["audio"]
    state = voice.state
    assert list(voice.stream("a", "第二句", None, 99)) == ["audio"]
    assert voice.state is state and state.chunk_index == 2
    assert [call[0] for call in runtime.calls] == ["new", "start", "continue"]
    assert runtime.calls[-1][2] == "第二句"
    assert list(voice.stream("b", "新回答", {"second": True}, 43)) == ["audio"]
    assert state.closed and voice.state is not state
    voice.close()
    voice.close()
    assert [call[0] for call in runtime.calls].count("close") == 2


def test_cancelling_stream_discards_state_before_next_answer():
    runtime = Runtime()
    voice = adapter(runtime)
    stream = voice.stream("a", "第一句", {}, 42)
    assert next(stream) == "audio"
    state = voice.state
    stream.close()
    assert state.closed and voice.state is None
    assert list(voice.stream("b", "新回答", {}, 43)) == ["audio"]
    voice.close()


def test_native_capacity_error_clears_state_and_propagates():
    runtime = Runtime()
    voice = adapter(runtime)
    list(voice.stream("a", "第一句", {}, 42))
    state = voice.state

    def fail(*a, **kw):
        raise ValueError("context limit")

    runtime.iter_continue = fail
    with pytest.raises(ValueError, match="context limit"):
        list(voice.stream("a", "第二句", None, 42))
    assert state.closed and voice.state is None


@pytest.mark.parametrize("full", [False, True])
def test_capacity_preflight_reserves_entire_decode_budget_without_discarding_state(
    monkeypatch, full
):
    runtime = Runtime()
    runtime.runtime = SimpleNamespace(config=SimpleNamespace(max_new_tokens=1500))

    class ContextError(RuntimeError):
        pass

    voice = adapter(runtime)
    monkeypatch.setitem(
        voice.stream.__globals__,
        "native_runtime",
        lambda: SimpleNamespace(ContinuationContextError=ContextError),
    )
    list(voice.stream("a", "开头", {}, 42))
    state = voice.state
    checks = []

    def preflight(state, text, **kwargs):
        checks.append((state, text, kwargs))
        if full:
            raise ContextError("full")

    runtime.preflight_continue = preflight
    assert voice.has_capacity("下一句") == (not full)
    assert checks == [(state, "下一句", {"estimated_audio_frames": 1500})]
    assert voice.state is state and not state.closed


def test_capacity_preflight_does_not_swallow_other_failures(monkeypatch):
    runtime = Runtime()
    runtime.runtime = SimpleNamespace(config=SimpleNamespace(max_new_tokens=1500))
    voice = adapter(runtime)

    class ContextError(RuntimeError):
        pass

    monkeypatch.setitem(
        voice.stream.__globals__,
        "native_runtime",
        lambda: SimpleNamespace(ContinuationContextError=ContextError),
    )
    list(voice.stream("a", "开头", {}, 42))

    def fail(*a, **kw):
        raise RuntimeError("unexpected failure")

    runtime.preflight_continue = fail
    with pytest.raises(RuntimeError, match="unexpected failure"):
        voice.has_capacity("下一句")
