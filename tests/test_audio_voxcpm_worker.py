"""Unit tests for VoxCPM2 standalone TTS worker (no GPU required)."""

import importlib.util
import json
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/audio_voxcpm_worker.py"
spec = importlib.util.spec_from_file_location("audio_voxcpm_worker", SCRIPT)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class FakeVoxCPM:
    def __init__(self, sample_rate: int = 48000):
        self.tts_model = SimpleNamespace(sample_rate=sample_rate)
        self.calls: list[dict] = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        t = np.linspace(0, 0.2, int(self.tts_model.sample_rate * 0.2), endpoint=False)
        return (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)


def _base_request(tmp_path: Path, **overrides) -> dict:
    req = {
        "text": "你好，这是一次测试。",
        "model_root": str(tmp_path / "models/audio/voxcpm2"),
        "output": str(tmp_path / "out.wav"),
        "metadata_output": str(tmp_path / "out.metadata.json"),
        "seed": 42,
    }
    req.update(overrides)
    return req


def test_four_modes_routing_and_output_wav(tmp_path):
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFFfake")

    cases = [
        ("voice_design", {"instruct": "温柔女声"}, "(温柔女声)你好，这是一次测试。", False, False),
        (
            "controllable_clone",
            {"reference": str(ref), "instruct": "轻快兴奋", "reference_text": "忽略这段"},
            "(轻快兴奋)你好，这是一次测试。",
            True,
            False,
        ),
        (
            "ultimate_clone",
            {"reference": str(ref), "reference_text": "参考原话。"},
            "你好，这是一次测试。",
            True,
            True,
        ),
        ("basic_clone", {"reference": str(ref)}, "你好，这是一次测试。", True, False),
    ]
    for idx, (expected_mode, extra, expected_text, has_ref, has_prompt) in enumerate(cases):
        fake = FakeVoxCPM()
        out = tmp_path / f"{idx}.wav"
        meta = tmp_path / f"{idx}.metadata.json"
        req = _base_request(tmp_path, output=str(out), metadata_output=str(meta), **extra)
        result = worker.run(req, model_factory=lambda _root, f=fake: f)
        assert result["model"] == "voxcpm2"
        assert result["mode"] == expected_mode
        assert result["sample_rate"] == 48000
        assert len(fake.calls) == 1
        call = fake.calls[0]
        assert call["text"] == expected_text
        assert ("reference_wav_path" in call) is has_ref
        assert ("prompt_wav_path" in call and "prompt_text" in call) is has_prompt
        with wave.open(str(out), "rb") as handle:
            assert handle.getnchannels() == 1
            assert handle.getsampwidth() == 2
            assert handle.getframerate() == 48000
            assert handle.getnframes() == 9600
        assert json.loads(meta.read_text(encoding="utf-8"))["mode"] == expected_mode


def test_long_voice_design_splits_and_anchors_subsequent_segments(tmp_path):
    fake = FakeVoxCPM()
    long_text = (
        "。".join([f"第{i}句话，用来验证长文本自动分段和音色锚定能力" for i in range(15)]) + "。"
    )
    req = _base_request(tmp_path, text=long_text, instruct="沉稳男声")
    result = worker.run(req, model_factory=lambda _root: fake)
    assert len(fake.calls) >= 2
    assert "reference_wav_path" not in fake.calls[0]
    for call in fake.calls[1:]:
        assert call["reference_wav_path"].endswith("anchor.wav")
        assert call["text"].startswith("(沉稳男声)")
    assert result["segments"][0]["anchored"] is False
    assert all(seg["anchored"] is True for seg in result["segments"][1:])


def test_rejects_missing_reference_and_instruct(tmp_path):
    with pytest.raises(ValueError, match="音色描述或参考音频"):
        worker.run(_base_request(tmp_path), model_factory=lambda _root: FakeVoxCPM())
