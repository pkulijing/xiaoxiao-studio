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


def test_long_source_and_short_reference_have_separate_limits(worker, monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "soundfile",
        SimpleNamespace(read=lambda *a, **kw: (np.ones((16000 * 600, 1), dtype=np.float32), 16000)),
    )
    assert len(worker.validate_audio(Path("source.wav"), max_duration=600)[0]) == 16000 * 600
    with pytest.raises(ValueError, match="duration"):
        worker.validate_audio(Path("reference.wav"), max_duration=90)


@pytest.mark.parametrize("length", [8000, 320000, 320001, 9600123])
def test_window_conversion_covers_every_source_sample(worker, length):
    source = np.sin(np.arange(length, dtype=np.float32) * 0.03)
    calls = []

    def render(window):
        calls.append(len(window))
        # Model drops a tail: supplied right context must absorb this loss.
        return window[:-2800]

    result, metadata = worker.convert_windows(source, render)
    np.testing.assert_allclose(result, source, atol=1e-6)
    assert max(calls) <= 23 * 16000
    assert metadata["covered_source_samples"] == length
    assert metadata["window_count"] == len(calls)


def test_window_conversion_preserves_silent_middle(worker):
    source = np.concatenate([np.ones(320000), np.zeros(320000), np.ones(320000)])
    result, _ = worker.convert_windows(source, lambda window: window[:-2800])
    np.testing.assert_allclose(result, source, atol=1e-6)


def test_window_conversion_rejects_missing_tail_instead_of_padding(worker):
    with pytest.raises(RuntimeError, match="cover"):
        worker.convert_windows(np.ones(16000), lambda window: window[:100])


def test_window_conversion_skips_only_fully_silent_context(worker):
    source = np.concatenate([np.ones(320000), np.zeros(960000), np.ones(320000)])
    calls = []

    def render(window):
        assert np.any(window)
        calls.append(len(window))
        return window[:-2800]

    result, metadata = worker.convert_windows(source, render)
    np.testing.assert_allclose(result, source, atol=1e-6)
    assert metadata["silent_window_count"] == 1
    assert len(calls) == 4


@pytest.mark.parametrize("converted", [np.ones((2, 40000)), np.full(40000, np.nan)])
def test_window_conversion_rejects_invalid_model_outputs(worker, converted):
    with pytest.raises(RuntimeError, match="cover"):
        worker.convert_windows(np.ones(8000), lambda window: converted)


@pytest.mark.parametrize("seconds", [600.01, 90.01])
def test_audio_limits_do_not_silently_truncate(worker, monkeypatch, seconds):
    monkeypatch.setitem(
        sys.modules,
        "soundfile",
        SimpleNamespace(
            read=lambda *a, **kw: (np.ones((round(16000 * seconds), 1), dtype=np.float32), 16000)
        ),
    )
    with pytest.raises(ValueError, match="duration"):
        worker.validate_audio(Path("fixture.wav"), max_duration=600 if seconds > 600 else 90)


def test_metadata_publication_is_utf8_under_ascii_locale(worker, monkeypatch, tmp_path):
    import json

    original = worker.tempfile.NamedTemporaryFile

    def ascii_default(*args, **kwargs):
        kwargs.setdefault("encoding", "ascii")
        return original(*args, **kwargs)

    monkeypatch.setattr(worker.tempfile, "NamedTemporaryFile", ascii_default)
    destination = tmp_path / "结果.json"
    worker.publish_metadata({"source": "/音频/参考.wav"}, destination)
    assert json.loads(destination.read_text(encoding="utf-8")) == {"source": "/音频/参考.wav"}
    assert list(tmp_path.iterdir()) == [destination]


def test_cli_reads_utf8_request_and_emits_ascii_safe_json(worker, monkeypatch, tmp_path):
    import io
    import json

    request_path = tmp_path / "request.json"
    request_path.write_text('{"source":"/音频/源.wav"}', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["audio_meanvc_worker.py", "--request", str(request_path)])
    monkeypatch.setattr(worker, "run", lambda request: {"output": request["source"]})
    buffer = io.BytesIO()
    stdout = io.TextIOWrapper(buffer, encoding="ascii")
    monkeypatch.setattr(sys, "stdout", stdout)
    assert worker.main() == 0
    stdout.flush()
    assert json.loads(buffer.getvalue().decode("ascii")) == {"output": "/音频/源.wav"}
