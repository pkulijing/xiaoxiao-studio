import importlib.util
import wave
from pathlib import Path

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
