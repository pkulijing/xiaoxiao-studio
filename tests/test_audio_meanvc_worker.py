"""MeanVC2 input, failure and PCM publication contracts without model dependencies."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture
def worker():
    path = Path(__file__).resolve().parents[1] / "scripts/audio_meanvc_worker.py"
    spec = importlib.util.spec_from_file_location("audio_meanvc_worker", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_meanvc_rejects_unsupported_style_mode_before_loading_models(worker):
    with pytest.raises(ValueError, match="conversion_mode"):
        worker.validate_request({"conversion_mode": "style"})


def test_meanvc_rejects_relative_input(worker):
    with pytest.raises(ValueError, match="absolute"):
        worker.validate_request({"source": "relative.wav"})


def test_meanvc_does_not_overwrite_existing_output(worker, tmp_path):
    source, output = tmp_path / "input.wav", tmp_path / "output.wav"
    source.touch()
    output.write_bytes(b"original")
    request = {
        "source": str(source),
        "reference": str(source),
        "model_root": str(tmp_path),
        "repo_root": str(tmp_path),
        "output": str(output),
        "metadata_output": str(tmp_path / "metadata.json"),
    }
    with pytest.raises(FileExistsError):
        worker.validate_request(request)
    assert output.read_bytes() == b"original"


@pytest.mark.parametrize(
    ("samples", "message"),
    [
        (np.zeros((16000, 1)), "silent"),
        (np.ones((100, 1)), "duration"),
        (np.full((16000, 1), np.nan), "non-finite"),
    ],
)
def test_meanvc_rejects_invalid_decoded_audio(worker, monkeypatch, samples, message):
    # soundfile belongs to the isolated inference environment. These cases
    # explicitly vary decoder output; the real decoder/model path has GPU samples.
    monkeypatch.setitem(
        sys.modules, "soundfile", SimpleNamespace(read=lambda *a, **kw: (samples, 16000))
    )
    with pytest.raises(ValueError, match=message):
        worker.validate_audio(Path("fixture.wav"))


def test_meanvc_pcm_output_avoids_clipping_without_amplifying_quiet_samples(worker):
    samples, peak, gain = worker.prepare_waveform(np.array([-2.0, 1.0]))
    np.testing.assert_allclose(samples, [-0.98, 0.49])
    assert peak == 2.0 and gain == pytest.approx(0.49)
    quiet = np.array([-0.3, 0.2])
    samples, _, gain = worker.prepare_waveform(quiet)
    np.testing.assert_array_equal(samples, quiet)
    assert gain == 1.0


def test_meanvc_atomic_publication_refuses_racing_existing_file(worker, tmp_path):
    temporary, destination = tmp_path / "temporary.wav", tmp_path / "output.wav"
    temporary.write_bytes(b"generated")
    worker.publish_exclusive(temporary, destination)
    assert destination.read_bytes() == b"generated"
    with pytest.raises(FileExistsError):
        worker.publish_exclusive(temporary, destination)
    assert destination.read_bytes() == b"generated"
