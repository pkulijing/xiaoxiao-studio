import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from minimax.voice_call_runner import VoiceCallRunner


class Worker:
    def __init__(self, kind):
        self.kind = kind
        self.closed = False
        self.requests = []
        self.consumed = 0

    def events(self, payload, *, check):
        self.requests.append(payload)
        check()
        if payload["action"] == "init":
            yield {"event": "initialized"}
        elif payload["action"] == "reset":
            yield {"event": "reset"}
        elif self.kind == "asr":
            yield {"event": "transcript", "text": "你好"}
        else:
            for _ in range(2):
                check()
                yield {
                    "event": "audio",
                    "pcm": base64.b64encode(b"\x01\x00" * 240).decode(),
                    "sample_rate": 24000,
                }
                self.consumed += 1
            yield {"event": "speech", "seconds": 0.02}
        yield {"event": "done"}

    def close(self):
        self.closed = True


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    monkeypatch.setattr("minimax.voice_call_runner.main_checkout", lambda repo: tmp_path)
    runner = VoiceCallRunner(tmp_path)
    workers = {name: Worker(name) for name in ("speech", "asr")}
    runner.workers = list(workers.values())
    monkeypatch.setattr(runner, "_worker", lambda kind, folder: workers[kind])
    source = SimpleNamespace(chat=lambda *args, **kwargs: iter(["你好呀。", "今天怎么样？"]))
    monkeypatch.setattr(runner, "text_source", lambda: source)
    job = {"persona": "朋友", "instruct": "成年女性", "voice_mode": "description"}
    runner.prepare(job, tmp_path, lambda event: None, lambda: None)
    return runner, workers


def test_prepare_transcribe_answer_main_entry_reuses_workers(prepared):
    runner, workers = prepared
    assert runner.transcribe(b"\x01\x00" * 8000, lambda: None) == "你好"
    events = []
    runner.answer([{"role": "user", "content": "你好"}], events.append, lambda: None, lambda: None)
    audio = [event for event in events if event["event"] == "audio"]
    assert audio and [event["sequence"] for event in audio] == list(range(len(audio)))
    assert all(len(base64.b64decode(event["pcm"])) < 65536 for event in audio)
    assert [request["action"] for request in workers["asr"].requests] == ["init", "transcribe"]
    assert workers["speech"].requests[0]["action"] == "init"
    assert not workers["speech"].closed
    assert not list(runner.folder.glob("incoming-*.wav"))
    runner.close()
    runner.close()
    assert all(worker.closed for worker in workers.values())


def test_answer_shares_continuation_id_and_resets_after_each_reply(prepared, monkeypatch):
    runner, workers = prepared
    monkeypatch.setattr(
        runner,
        "text_source",
        lambda: SimpleNamespace(
            chat=lambda *a, **kw: iter(["今天的天气很不错。", "我们去湖边走走吧。"])
        ),
    )
    before = len(workers["speech"].requests)
    for _ in range(2):
        runner.answer([], lambda _: None, lambda: None, lambda: None)
    requests = workers["speech"].requests[before:]
    resets = [r for r in requests if r["action"] == "reset"]
    spoken = [r for r in requests if r["action"] == "speak"]
    assert len(resets) == 2
    assert all(r.get("turn_id") for r in spoken)
    assert spoken[0]["turn_id"] == spoken[1]["turn_id"]
    assert spoken[1]["turn_id"] != spoken[2]["turn_id"]


def test_failed_worker_keeps_original_error_without_resetting_closed_process(prepared):
    runner, workers = prepared

    def fail(payload, *, check):
        assert payload["action"] == "speak", "closed worker must not receive reset"
        workers["speech"].closed = True
        raise RuntimeError("continuation context limit exceeded")
        yield

    workers["speech"].events = fail
    with pytest.raises(RuntimeError, match="context limit"):
        runner.answer([], lambda _: None, lambda: None, lambda: None)


@pytest.mark.parametrize(
    "pcm", [b"", b"x", b"\0\0" * 4799, b"\0\0" * 320001], ids=["empty", "odd", "short", "long"]
)
def test_transcribe_rejects_unbounded_or_misaligned_pcm(prepared, pcm):
    runner, workers = prepared
    with pytest.raises(ValueError):
        runner.transcribe(pcm, lambda: None)
    assert len(workers["asr"].requests) == 1


def test_cancel_drains_speech_and_keeps_worker_for_next_turn(prepared):
    runner, workers = prepared
    events = []
    cancelled = False

    def check():
        if cancelled:
            raise InterruptedError("cancel")

    def emit(event):
        nonlocal cancelled
        events.append(event)
        if event["event"] == "audio":
            cancelled = True

    before = workers["speech"].consumed
    with pytest.raises(InterruptedError):
        runner.answer([{"role": "user", "content": "一"}], emit, check, lambda: None)
    assert workers["speech"].consumed == before + 2
    assert not workers["speech"].closed
    assert len([event for event in events if event["event"] == "audio"]) == 1
    spoken = [r for r in workers["speech"].requests if r["action"] == "speak"]
    assert Path(spoken[-1]["cancel_path"]).exists() is False
    runner.answer(
        [{"role": "user", "content": "二"}], lambda event: None, lambda: None, lambda: None
    )


def test_close_before_prepare_prevents_worker_start(tmp_path, monkeypatch):
    monkeypatch.setattr("minimax.voice_call_runner.main_checkout", lambda repo: tmp_path)
    runner = VoiceCallRunner(tmp_path)
    runner.close()
    with pytest.raises(InterruptedError):
        runner.prepare({"instruct": "voice"}, tmp_path, lambda _: None, lambda: None)


def test_asr_worker_uses_configured_input_method_runtime_and_model(tmp_path, monkeypatch):
    monkeypatch.setattr("minimax.voice_call_runner.main_checkout", lambda repo: tmp_path)
    (tmp_path / ".env.local").write_text(
        "VOICE_ASR_PYTHON=/test/daobidao/bin/python3\nVOICE_ASR_MODEL_DIR=/test/models/qwen-asr\n"
    )
    calls = []
    monkeypatch.setattr(
        "minimax.voice_call_runner.NativeWorker",
        lambda argv, **kw: calls.append((argv, kw)) or SimpleNamespace(close=lambda: None),
    )
    runner = VoiceCallRunner(tmp_path)
    runner._worker("asr", tmp_path)
    argv, options = calls[0]
    assert argv[0] == "/test/daobidao/bin/python3"
    assert argv[-2:] == ["--model-root", "/test/models/qwen-asr"]
    assert options["cwd"] == Path("/test/daobidao/bin")
    assert options["env"]["CUDA_VISIBLE_DEVICES"] == ""


def test_default_asr_paths_use_explicit_test_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr("minimax.voice_call_runner.main_checkout", lambda repo: tmp_path)
    runner = VoiceCallRunner(tmp_path)
    assert runner.asr_paths() == (
        tmp_path / "home/.local/share/uv/tools/daobidao/bin/python3",
        tmp_path / "home/.cache/modelscope/hub/models/zengshuishui/Qwen3-ASR-onnx",
    )


def test_emit_cancel_race_drains_native_iterator(prepared):
    runner, workers = prepared
    before = workers["speech"].consumed

    def emit(event):
        if event["event"] == "audio":
            raise InterruptedError("cancel between poll and emit")

    with pytest.raises(InterruptedError):
        runner.answer([{"role": "user", "content": "你好"}], emit, lambda: None, lambda: None)
    assert workers["speech"].consumed == before + 2
    assert not workers["speech"].closed


def test_transcribe_cancel_waits_for_done_before_reusing_worker(prepared):
    runner, workers = prepared
    finished = []

    def events(payload, *, check):
        check()
        yield {"event": "transcript", "text": "你好"}
        finished.append(True)
        yield {"event": "done"}

    workers["asr"].events = events

    def cancel():
        raise InterruptedError("cancel")

    with pytest.raises(InterruptedError):
        runner.transcribe(b"\x01\x00" * 8000, cancel)
    assert finished == [True]
    assert runner.transcribe(b"\x01\x00" * 8000, lambda: None) == "你好"
