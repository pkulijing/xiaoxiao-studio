import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from minimax.chat_avatar_runner import ChatAvatarRunner


def test_prepared_reference_is_stable_and_persona_is_forwarded_each_turn(tmp_path, monkeypatch):
    import wave

    from PIL import Image

    original = tmp_path / "source.wav"
    with wave.open(str(original), "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        out.writeframes(b"\x20\x01" * 24000)
    image = tmp_path / "face.png"
    Image.new("RGB", (512, 512)).save(image)
    folder = tmp_path / "run"
    folder.mkdir()
    calls = []

    class Worker:
        def events(self, request, **kw):
            calls.append(request)
            return iter([])

    runner = ChatAvatarRunner(Path(__file__).resolve().parents[1])
    monkeypatch.setattr(runner, "_worker", lambda *args: Worker())
    monkeypatch.setattr(runner, "_say", lambda *args: folder / "warm.wav")
    monkeypatch.setattr(runner, "_video_audio", lambda *args: None)
    monkeypatch.setattr(runner, "_finish_video", lambda *args: None)
    events = []
    runner.prepare(
        {
            "voice_mode": "reference",
            "_reference_path": str(original),
            "reference_text": "准确声音",
            "persona": "林夏",
            "instruct": "",
        },
        image,
        folder,
        events.append,
        lambda: None,
    )
    init = next(c for c in calls if c.get("reference"))
    assert init["reference_text"] == "准确声音" and init["instruct"] == ""
    assert Path(init["reference"]).is_file() and init["reference"] != str(original)
    assert next(e for e in events if e["event"] == "voice_reference")["seconds"] == 1
    original.unlink()
    assert Path(init["reference"]).is_file()
    personas = []

    class Source:
        def chat(self, messages, *, persona, check, on_usage):
            personas.append((messages, persona))
            return iter(["你好呀。"])

    monkeypatch.setattr(runner, "text_source", lambda: Source())
    for question in ("你是谁", "还记得吗"):
        runner.answer(
            [{"role": "user", "content": question}], lambda e: None, lambda: None, lambda: None
        )
    assert [p for _, p in personas] == ["林夏", "林夏"]


def engine(tmp_path, size=100):
    spec = importlib.util.spec_from_file_location(
        "live_worker", Path(__file__).resolve().parents[1] / "scripts/live_avatar_worker.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    worker = module.BreezeEngine.__new__(module.BreezeEngine)
    worker.output, worker.index, worker.instruct = tmp_path, 0, ""
    worker.reference, worker.reference_text, worker.external_reference = (
        tmp_path / "chosen.wav",
        "已有音频准确文字",
        True,
    )
    worker.set_seeds = lambda _: None
    worker.tokenizer = worker.audio_tokenizer = worker.model = None
    worker.runtime = SimpleNamespace(
        config=SimpleNamespace(max_new_tokens=1500, max_seq_len=2048), sample_rate=24000
    )
    worker.select_template = lambda n: "ref_edit_tata" if n.get("instruction") else "ref_clone_tata"
    worker.get_template = lambda n: n
    captured = []

    def prepare(*args, **kw):
        captured.append((args[3][0], args[4], kw["guidance_scale"]))
        return {"input_ids": SimpleNamespace(shape=(1, size))}

    worker.prepare_inputs = prepare
    return worker, captured


def test_worker_keeps_chosen_reference_after_warmup_and_supports_expression(tmp_path):
    worker, captured = engine(tmp_path)

    class Audio:
        size = 2400

    class Stream:
        def __init__(self, path, **kw):
            path.write_bytes(b"wave")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def write(self, audio):
            pass

    worker.sf = SimpleNamespace(SoundFile=Stream)
    worker.np = SimpleNamespace(isfinite=lambda a: SimpleNamespace(all=lambda: True))
    worker.fast = True
    worker.runtime.iter_audio_chunks = lambda *a, **kw: iter(
        [SimpleNamespace(audio=Audio(), codec_frames=5)]
    )
    emitted = []
    for text in ("预热", "第一轮", "第二轮"):
        worker.run({"action": "speak", "text": text}, emitted.append)
    assert all(c[0]["ref_audio_path"] == str(tmp_path / "chosen.wav") for c in captured)
    assert all(c[1:] == ("ref_clone_tata", 1.0) for c in captured)
    worker.instruct = "更轻快一些"
    worker.run({"action": "speak", "text": "第三轮"}, emitted.append)
    assert captured[-1][1:] == ("ref_edit_tata", 4.0)
    assert worker.reference_text == "已有音频准确文字"
    worker.runtime.iter_audio_chunks = lambda *a, **kw: iter(
        [SimpleNamespace(audio=Audio(), codec_frames=1500)]
    )
    with pytest.raises(ValueError, match="达到实时解码上限"):
        worker.run({"action": "speak", "text": "过长解码"}, emitted.append)
    assert len(emitted) == 4
    assert not (tmp_path / "speech-0004.wav").exists()


def test_worker_rejects_context_overflow_before_decode(tmp_path):
    worker, _ = engine(tmp_path, size=1600)
    with pytest.raises(ValueError, match="超出实时上下文"):
        worker.run({"action": "speak", "text": "你好"}, lambda e: None)
    assert not (tmp_path / "speech-0000.wav").exists()
