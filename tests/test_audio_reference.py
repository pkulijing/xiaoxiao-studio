"""Reference extraction uses real local ffmpeg inputs and bounded upload streams."""

import io
import subprocess
import wave

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from minimax.audio_reference import AudioReference, ReferenceTooLargeError
from minimax.audio_reference_routes import register_audio_reference_routes


class Service:
    def upload(self, content, filename):
        self.content, self.filename = content, filename
        with wave.open(io.BytesIO(content)) as audio:
            assert audio.getnchannels() == 1
            assert audio.getframerate() == 24000
            assert audio.getsampwidth() == 2
            seconds = audio.getnframes() / audio.getframerate()
        return {
            "id": "reference-1",
            "media_type": "audio/wav",
            "duration": seconds,
            "name": filename,
        }


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    folder = tmp_path_factory.mktemp("reference-media")
    mp3, mp4, silent = folder / "long.mp3", folder / "clip.mp4", folder / "silent.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=180",
            "-c:a",
            "libmp3lame",
            str(mp3),
        ],
        check=True,
        timeout=20,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=16x16:r=1:d=40",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:duration=40",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-shortest",
            str(mp4),
        ],
        check=True,
        timeout=20,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=16x16:r=1:d=15",
            "-c:v",
            "mpeg4",
            str(silent),
        ],
        check=True,
        timeout=20,
    )
    return mp3, mp4, silent


def test_route_crops_long_mp3_without_return_envelope(sources):
    service, app = Service(), FastAPI()
    register_audio_reference_routes(app, service)
    with sources[0].open("rb") as source:
        result = TestClient(app).post(
            "/api/audio/reference",
            files={"file": ("../采访.mp3", source, "audio/mpeg")},
            data={"start": 120, "end": 132},
        )
    assert result.status_code == 200, result.text
    assert result.json()["id"] == "reference-1"
    assert result.json()["duration"] == pytest.approx(12, abs=0.05)
    assert service.filename.startswith("采访_") and service.filename.endswith(".wav")
    assert "/" not in service.filename


@pytest.mark.parametrize(("start", "end"), [(0, 5), (5, 35)])
def test_mp4_audio_and_selection_boundaries(sources, start, end):
    service = Service()
    with sources[1].open("rb") as source:
        result = AudioReference.create(service, source, "video.mp4", start, end)
    assert result["duration"] == pytest.approx(end - start, abs=0.05)


def test_rejects_video_without_audio(sources):
    with sources[2].open("rb") as source, pytest.raises(ValueError, match="音轨"):
        AudioReference.create(Service(), source, "silent.mp4", 0, 5)


@pytest.mark.parametrize(
    ("start", "end"),
    [(-1, 6), (0, 4.99), (0, 30.01), (12, 8), (float("nan"), 12), (0, float("inf")), (179, 190)],
)
def test_invalid_ranges(sources, start, end):
    with sources[0].open("rb") as source, pytest.raises(ValueError):
        AudioReference.create(Service(), source, "long.mp3", start, end)


def test_stream_limit_and_actual_container_mismatch(sources, monkeypatch):
    monkeypatch.setattr(AudioReference, "MAX_BYTES", 16)
    with pytest.raises(ReferenceTooLargeError):
        AudioReference.create(Service(), io.BytesIO(b"x" * 17), "too-big.mp3", 0, 5)
    monkeypatch.setattr(AudioReference, "MAX_BYTES", 200 * 1024**2)
    with sources[0].open("rb") as source, pytest.raises(ValueError, match="类型"):
        AudioReference.create(Service(), source, "fake.mp4", 0, 5)


@pytest.mark.parametrize(
    ("suffix", "codec", "container"),
    [
        (".wav", "pcm_s16le", "wav"),
        (".flac", "flac", "flac"),
        (".m4a", "aac", "ipod"),
        (".ogg", "libopus", "ogg"),
        (".webm", "libopus", "webm"),
    ],
)
def test_recording_and_audio_formats(tmp_path, suffix, codec, container):
    source = tmp_path / ("recording" + suffix)
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=8",
        "-c:a",
        codec,
        "-f",
        container,
    ]
    if suffix == ".webm":
        # Non-seekable WebM resembles MediaRecorder: no container duration.
        generated = subprocess.run([*args, "pipe:1"], check=True, capture_output=True, timeout=10)
        source.write_bytes(generated.stdout)
        assert AudioReference.probe(source, suffix) is None
    else:
        subprocess.run([*args, str(source)], check=True, capture_output=True, timeout=10)
    with source.open("rb") as stream:
        result = AudioReference.create(Service(), stream, source.name, 1, 6)
    assert result["duration"] == pytest.approx(5, abs=0.05)


def test_silent_audio_is_rejected(tmp_path):
    source = tmp_path / "silent.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 24000 * 8)
    with source.open("rb") as stream, pytest.raises(ValueError, match="静音"):
        AudioReference.create(Service(), stream, "silent.wav", 0, 5)
