import base64
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture
def engine(tmp_path, monkeypatch):
    scripts = Path(__file__).parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location(
        "voice_speech_worker", scripts / "voice_speech_worker.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = module.StreamingBreezeEngine.__new__(module.StreamingBreezeEngine)
    engine.np = np
    engine.index = 0
    engine.output = tmp_path
    engine.reference = tmp_path / "reference.wav"
    engine.reference_text = "固定参考音"
    engine.external_reference = True
    engine.instruct = ""
    engine.tokenizer = engine.audio_tokenizer = engine.model = object()
    engine.set_seeds = lambda _: None
    engine.select_template = lambda _: "ref_clone_tata"
    engine.get_template = lambda _: None
    engine.prepare_inputs = lambda *args, **kwargs: {"input_ids": np.zeros((1, 74))}
    engine.runtime = SimpleNamespace(
        config=SimpleNamespace(max_new_tokens=1500, max_seq_len=2048), sample_rate=24000
    )
    return engine


def request(engine):
    return {"action": "speak", "text": "你好呀", "cancel_path": str(engine.output / "cancel-test")}


def test_stream_delivers_first_audio_before_native_generation_finishes(engine):
    events = []
    closed = []

    def chunks(*args, **kwargs):
        try:
            yield SimpleNamespace(audio=np.ones(240, dtype=np.float32) * 0.1, codec_frames=1)
            assert len(events) == 1 and events[0]["event"] == "audio"
            yield SimpleNamespace(audio=np.ones(240, dtype=np.float32) * 0.2, codec_frames=1)
        finally:
            closed.append(True)

    engine.runtime.iter_audio_chunks = chunks
    engine.run(request(engine), events.append)
    assert [event["event"] for event in events] == ["audio", "audio", "speech"]
    assert len(base64.b64decode(events[0]["pcm"])) == 480
    assert events[-1]["voice_template"] == "ref_clone_tata"
    assert engine.reference_text == "固定参考音"
    assert closed == [True]


def test_cancel_closes_native_generator_and_keeps_engine_reference(engine):
    events, closed = [], []

    def chunks(*args, **kwargs):
        try:
            for _ in range(4):
                yield SimpleNamespace(audio=np.ones(240, dtype=np.float32) * 0.1, codec_frames=1)
        finally:
            closed.append(True)

    def emit(event):
        events.append(event)
        (engine.output / "cancel-test").touch()

    engine.runtime.iter_audio_chunks = chunks
    engine.run(request(engine), emit)
    assert [event["event"] for event in events] == ["audio", "cancelled"]
    assert closed == [True] and engine.reference_text == "固定参考音"
    (engine.output / "cancel-test").unlink()
    engine.run(request(engine), lambda event: None)
    assert closed == [True, True]


def test_capacity_guard_prevents_silent_incomplete_synthesis(engine):
    engine.prepare_inputs = lambda *args, **kwargs: {"input_ids": np.zeros((1, 1600))}
    with pytest.raises(ValueError, match="实时上下文"):
        engine.run(request(engine), lambda _: pytest.fail("must reject before audio"))


def test_pcm_transport_splits_large_native_chunks(engine):
    def chunks(*args, **kwargs):
        yield SimpleNamespace(audio=np.ones(100000, dtype=np.float32) * 0.1, codec_frames=1)

    engine.runtime.iter_audio_chunks = chunks
    events = []
    engine.run(request(engine), events.append)
    sizes = [len(base64.b64decode(event["pcm"])) for event in events if event["event"] == "audio"]
    assert len(sizes) > 1 and sum(sizes) == 200000
    assert max(sizes) <= 32768


def test_codec_limit_is_error_instead_of_complete_output(engine):
    def chunks(*args, **kwargs):
        yield SimpleNamespace(audio=np.ones(240, dtype=np.float32), codec_frames=1500)

    engine.runtime.iter_audio_chunks = chunks
    with pytest.raises(ValueError, match="解码上限"):
        engine.run(request(engine), lambda _: pytest.fail("must reject incomplete chunk"))


def test_worker_continues_without_rebuilding_reference_and_reset_releases_state(engine):
    prepared, seen, closed = [], [], []
    engine.prepare_inputs = lambda *a, **kw: (
        prepared.append(True) or {"input_ids": np.zeros((1, 74))}
    )

    class Continuation:
        state = None
        turn = None

        def continuing(self, turn):
            return self.state is not None and self.turn == turn

        def stream(self, turn, text, inputs, seed):
            seen.append((turn, text, inputs))
            self.turn, self.state = turn, SimpleNamespace(cache_length=120)
            yield SimpleNamespace(audio=np.ones(240, dtype=np.float32), codec_frames=1)

        def close(self):
            closed.append(self.state)
            self.state = None

    engine.continuation = Continuation()
    events = []
    for text in ["今天的天气很不错，", "我们一起出去走走吧。"]:
        engine.run({**request(engine), "turn_id": "one", "text": text}, events.append)
    assert len(prepared) == 1 and seen[1][2] is None
    assert [e["event"] for e in events] == ["audio", "speech", "audio", "speech"]
    engine.run({"action": "reset"}, events.append)
    assert closed and engine.continuation.state is None and events[-1] == {"event": "reset"}


@pytest.mark.parametrize("external", [False, True])
def test_turn_delivery_uses_native_direction_with_fixed_reference(engine, external):
    captured = []
    engine.external_reference = external
    engine.instruct = "温柔的成年女声。"
    engine.prepare_inputs = lambda *a, **kw: (
        captured.append((a[3][0], kw)) or {"input_ids": np.zeros((1, 74))}
    )

    def chunks(*a, **kw):
        yield SimpleNamespace(audio=np.ones(240, dtype=np.float32), codec_frames=1)

    engine.runtime.iter_audio_chunks = chunks
    for delivery in ("轻松愉快。", "认真平静。"):
        engine.run({**request(engine), "delivery": delivery}, lambda _: None)
    assert all(c[0]["ref_audio_path"] == str(engine.reference) for c in captured)
    assert "轻松愉快。" in captured[0][0]["instruction"]
    assert "认真平静。" in captured[1][0]["instruction"]
    assert "轻松愉快。" not in captured[1][0]["instruction"]
    assert all("温柔的成年女声。" in c[0]["instruction"] for c in captured)
    assert all(c[1]["guidance_scale"] == 4 for c in captured)


def test_turn_cannot_change_delivery_while_reusing_continuation(engine):
    class Continuation:
        state = SimpleNamespace(cache_length=120)

        def continuing(self, turn):
            return turn == "one"

    engine.continuation = Continuation()
    engine.turn_delivery = "开心。"
    with pytest.raises(ValueError, match="语气"):
        engine.run({**request(engine), "turn_id": "one", "delivery": "失落。"}, lambda _: None)


@pytest.mark.parametrize("delivery", [None, 123, "字" * 121])
def test_worker_rejects_invalid_delivery_before_inference(engine, delivery):
    with pytest.raises(ValueError, match="语气"):
        engine.run({**request(engine), "delivery": delivery}, lambda _: None)
