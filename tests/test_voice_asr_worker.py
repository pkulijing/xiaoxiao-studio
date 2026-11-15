import importlib.util
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest


def module():
    spec = importlib.util.spec_from_file_location(
        "voice_asr_worker", Path(__file__).parents[1] / "scripts/voice_asr_worker.py"
    )
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def wav(path, samples=8000, rate=16000, channels=1):
    with wave.open(str(path), "wb") as output:
        output.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(b"\x01\x01" * samples * channels)


def test_read_pcm_accepts_native_input(tmp_path):
    path = tmp_path / "input.wav"
    wav(path)
    assert len(module().read_pcm(path)) == 16000


@pytest.mark.parametrize(
    "kwargs", [{"samples": 4799}, {"samples": 320001}, {"rate": 24000}, {"channels": 2}]
)
def test_read_pcm_rejects_wrong_format_and_bounds(tmp_path, kwargs):
    path = tmp_path / "input.wav"
    wav(path, **kwargs)
    with pytest.raises(ValueError):
        module().read_pcm(path)


def test_qwen_backend_uses_existing_local_cpu_model_and_chinese_prefix(tmp_path, monkeypatch):
    worker = module()
    calls = []
    backend = SimpleNamespace(_runner=None, _tokenizer=None, cache_root=None)
    native = SimpleNamespace(
        Qwen3ASRSTT=lambda variant: calls.append(("variant", variant)) or backend
    )
    modules = {
        "daobidao.stt.qwen3.qwen3_asr": native,
        "daobidao.stt.qwen3._onnx_runner": SimpleNamespace(
            Qwen3ONNXRunner=lambda path, **kw: calls.append(("runner", path, kw)) or "runner"
        ),
        "daobidao.stt.qwen3._tokenizer": SimpleNamespace(
            Qwen3Tokenizer=lambda path: calls.append(("tokenizer", path)) or "tokenizer"
        ),
        "daobidao.stt.qwen3._prompt": SimpleNamespace(
            build_prompt=lambda count: f"audio:{count}\nassistant\n"
        ),
        "daobidao.stt.qwen3._feature": SimpleNamespace(
            pad_or_trim=lambda audio, *, length: audio[:length]
        ),
    }
    monkeypatch.setattr(worker, "import_module", modules.__getitem__)
    result = worker.create_qwen_backend(tmp_path)
    assert result is backend
    assert backend.cache_root == tmp_path and backend._runner == "runner"
    assert backend._tokenizer == "tokenizer"
    assert calls == [
        ("variant", "0.6B"),
        ("runner", tmp_path / "model_0.6B", {"providers": ["CPUExecutionProvider"]}),
        ("tokenizer", tmp_path / "tokenizer"),
    ]
    assert native.build_prompt(7) == "audio:7\nassistant\nlanguage Chinese<asr_text>"
    assert native.pad_or_trim([1, 2, 3]) == [1, 2, 3]


def test_qwen_engine_passes_original_validated_wav_and_skips_silence(tmp_path, monkeypatch):
    worker = module()
    seen = []
    monkeypatch.setattr(
        worker,
        "create_qwen_backend",
        lambda root: SimpleNamespace(transcribe=lambda data: seen.append(data) or " 你好，世界。 "),
    )
    engine = worker.QwenEngine(tmp_path)
    source = tmp_path / "input.wav"
    wav(source)
    assert engine.transcribe(source) == "你好，世界。"
    assert seen == [source.read_bytes()]
    with wave.open(str(source), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0\0" * 8000)
    assert engine.transcribe(source) == ""
    assert len(seen) == 1
