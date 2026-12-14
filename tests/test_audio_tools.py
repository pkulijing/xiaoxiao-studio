"""真实音频转换、拼接顺序、限制与资源归属。"""

import io
import math
import struct
import subprocess
import wave

import pytest

from minimax.audio_source_routes import SourceTooLargeError
from minimax.audio_tools import AudioTools
from tests.test_mobile_service import setup as setup


def wav_fixture(path, *, rate=16000, channels=1, frequency=440, seconds=0.3):
    samples = [
        int(9000 * math.sin(2 * math.pi * frequency * i / rate))
        for i in range(round(rate * seconds))
    ]
    with wave.open(str(path), "wb") as writer:
        writer.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(b"".join(struct.pack("<h", value) * channels for value in samples))
    return path


def test_convert_real_wav_registers_only_mp3_development(setup, tmp_path):
    _, _, service = setup
    source = wav_fixture(tmp_path / "voice.wav")
    with source.open("rb") as stream, service.origins.using("development"):
        result = AudioTools(service).convert(stream, "voice.wav")
    assert result["media_type"] == "audio/mpeg"
    assert result["origin"] == "development"
    assert result["name"] == "voice.mp3"
    assert abs(result["duration"] - 0.3) < 0.1
    assert service.file_path(result["id"]).suffix == ".mp3"
    assert len(service.unused_uploads(origin="development")) == 1
    assert len(list(service.roots["input"].iterdir())) == 1


def test_merge_mixed_formats_resamples_and_preserves_order(setup, tmp_path):
    _, _, service = setup
    first = wav_fixture(tmp_path / "first.wav", rate=16000, frequency=440)
    second_wav = wav_fixture(tmp_path / "second.wav", rate=48000, channels=2, frequency=880)
    second = tmp_path / "second.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(second_wav), str(second)], check=True)
    with first.open("rb") as a, second.open("rb") as b:
        result = AudioTools(service).merge([(a, first.name), (b, second.name)], "wav")
    with wave.open(str(service.file_path(result["id"]))) as reader:
        assert reader.getframerate() == 44100
        assert reader.getnchannels() == 2
        values = struct.unpack(
            "<" + "h" * reader.getnframes() * 2, reader.readframes(reader.getnframes())
        )[::2]

    def crossings(start, end):
        section = values[round(start * 44100) : round(end * 44100)]
        return sum(a <= 0 < b for a, b in zip(section, section[1:], strict=False))

    assert abs(result["duration"] - 0.6) < 0.04
    assert 85 <= crossings(0.05, 0.25) <= 90
    assert 173 <= crossings(0.35, 0.55) <= 178


@pytest.mark.parametrize(
    "name,data", [("bad.wav", b"bad"), ("bad.mp3", b"bad"), ("wrong.txt", b"bad")]
)
def test_invalid_input_and_partial_merge_cleanup(setup, tmp_path, name, data):
    _, _, service = setup
    good = wav_fixture(tmp_path / "good.wav")
    with good.open("rb") as stream, pytest.raises(ValueError):
        AudioTools(service).merge([(stream, good.name), (io.BytesIO(data), name)], "mp3")
    assert service.unused_uploads() == []
    assert list(service.roots["input"].iterdir()) == []


def test_size_duration_count_and_format_limits(setup, tmp_path, monkeypatch):
    _, _, service = setup
    tool = AudioTools(service)
    with pytest.raises(ValueError):
        tool.merge([], "mp3")
    with pytest.raises(ValueError):
        tool.merge([(io.BytesIO(), "a.wav")] * 2, "ogg")
    monkeypatch.setattr(AudioTools, "MAX_BYTES", 2)
    with pytest.raises(SourceTooLargeError):
        tool.convert(io.BytesIO(b"123"), "a.wav")
    monkeypatch.setattr(AudioTools, "MAX_BYTES", 200 * 1024 * 1024)
    monkeypatch.setattr(AudioTools, "MAX_DURATION", 0.1)
    source = wav_fixture(tmp_path / "long.wav")
    with source.open("rb") as stream, pytest.raises(ValueError):
        tool.convert(stream, source.name)
    assert list(service.roots["input"].iterdir()) == []


def test_real_routes_auth_csrf_origin_and_download(setup, tmp_path):
    from fastapi.testclient import TestClient

    from minimax.mobile_app import create_app

    config, fake, _ = setup
    source = wav_fixture(tmp_path / "route.wav")
    content = source.read_bytes()
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert (
            client.post(
                "/api/audio/tools/convert", files={"file": ("route.wav", content)}
            ).status_code
            == 401
        )
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        assert (
            client.post(
                "/api/audio/tools/convert", files={"file": ("route.wav", content)}
            ).status_code
            == 403
        )
        headers = {"X-CSRF-Token": csrf, "X-MiniMax-Origin": "development"}
        result = client.post(
            "/api/audio/tools/convert", files={"file": ("route.wav", content)}, headers=headers
        )
        assert result.status_code == 200, result.text
        audio = result.json()
        assert audio["origin"] == "development"
        assert client.get("/api/files/" + audio["id"]).headers["content-type"] == "audio/mpeg"
        merged = client.post(
            "/api/audio/tools/merge",
            files=[("files", ("a.wav", content)), ("files", ("b.wav", content))],
            data={"output_format": "wav"},
            headers=headers,
        )
        assert merged.status_code == 200, merged.text
        assert merged.json()["media_type"] == "audio/wav"
        assert merged.json()["origin"] == "development"
        invalid = client.post(
            "/api/audio/tools/merge", files=[("files", ("a.wav", content))], headers=headers
        )
        assert invalid.status_code == 400
        assert (
            client.post("/api/files/" + audio["id"] + "/delete", headers=headers).status_code == 200
        )


def test_merge_mp3_default_and_reject_disguised_content(setup, tmp_path):
    _, _, service = setup
    source = wav_fixture(tmp_path / "source.wav")
    with source.open("rb") as first, source.open("rb") as second:
        result = AudioTools(service).merge([(first, "a.wav"), (second, "b.wav")])
    assert result["media_type"] == "audio/mpeg"
    assert result["name"] == "a-合并.mp3"
    assert abs(result["duration"] - 0.6) < 0.1
    before = set(service.roots["input"].iterdir())
    with (
        source.open("rb") as first,
        source.open("rb") as disguised,
        pytest.raises(ValueError, match="实际格式"),
    ):
        AudioTools(service).merge([(first, "a.wav"), (disguised, "b.mp3")])
    assert set(service.roots["input"].iterdir()) == before


def test_encoder_and_registration_failure_remove_all_staged_files(setup, tmp_path, monkeypatch):
    _, _, service = setup
    source = wav_fixture(tmp_path / "source.wav")

    def fail_registration(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(service, "_register", fail_registration)
    with source.open("rb") as stream, pytest.raises(RuntimeError, match="database"):
        AudioTools(service).convert(stream, "source.wav")
    assert list(service.roots["input"].iterdir()) == []
    assert service.unused_uploads() == []

    def fail_encode(*args, **kwargs):
        raise ValueError("encoder unavailable")

    monkeypatch.setattr(AudioTools, "_run", fail_encode)
    with source.open("rb") as stream, pytest.raises(ValueError, match="encoder"):
        AudioTools(service).convert(stream, "source.wav")
    assert list(service.roots["input"].iterdir()) == []


def test_truncated_container_is_rejected_and_silence_is_valid(setup, tmp_path):
    _, _, service = setup
    source = wav_fixture(tmp_path / "source.wav")
    truncated = source.read_bytes()[:1000]
    with pytest.raises(ValueError):
        AudioTools(service).convert(io.BytesIO(truncated), "broken.wav")
    assert list(service.roots["input"].iterdir()) == []
    silent = wav_fixture(tmp_path / "silent.wav", frequency=0)
    with silent.open("rb") as stream:
        result = AudioTools(service).convert(stream, silent.name)
    assert result["duration"] > 0


def test_truncated_mp3_does_not_publish_partial_merge(setup, tmp_path):
    _, _, service = setup
    source = wav_fixture(tmp_path / "long.wav", seconds=2)
    encoded = tmp_path / "long.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), str(encoded)], check=True)
    truncated = encoded.read_bytes()[: len(encoded.read_bytes()) // 2]
    with source.open("rb") as good, pytest.raises(ValueError):
        AudioTools(service).merge([(good, "good.wav"), (io.BytesIO(truncated), "broken.mp3")])
    assert list(service.roots["input"].iterdir()) == []


def test_mp3_album_cover_is_allowed(setup, tmp_path):
    from PIL import Image

    _, _, service = setup
    source = wav_fixture(tmp_path / "voice.wav")
    cover = tmp_path / "cover.jpg"
    Image.new("RGB", (16, 16), "red").save(cover)
    encoded = tmp_path / "covered.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(source),
            "-i",
            str(cover),
            "-map",
            "0:a",
            "-map",
            "1:v",
            "-c:a",
            "libmp3lame",
            "-c:v",
            "copy",
            "-disposition:v:0",
            "attached_pic",
            str(encoded),
        ],
        check=True,
    )
    with encoded.open("rb") as first, source.open("rb") as second:
        result = AudioTools(service).merge([(first, encoded.name), (second, source.name)])
    assert result["media_type"] == "audio/mpeg"


def test_real_asgi_disconnect_cancels_worker(setup, monkeypatch):
    import asyncio
    import threading
    import time

    import httpx
    from fastapi import FastAPI

    from minimax.audio_tools_routes import register_audio_tools_routes

    _, _, service = setup
    started, observed = threading.Event(), threading.Event()

    def conversion(self, stream, filename, *, cancel_event=None):
        started.set()
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                observed.set()
                raise ValueError("cancelled")
            time.sleep(0.01)
        return {"id": "unexpected"}

    monkeypatch.setattr(AudioTools, "convert", conversion)
    app = FastAPI()
    register_audio_tools_routes(app, service)
    request = httpx.Request(
        "POST", "http://test/api/audio/tools/convert", files={"file": ("a.wav", b"fixture")}
    )
    body = request.read()

    async def probe():
        sent_body = False

        async def receive():
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            if not started.is_set():
                await asyncio.sleep(100)
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/audio/tools/convert",
            "raw_path": b"/api/audio/tools/convert",
            "query_string": b"",
            "headers": [(key.lower(), value) for key, value in request.headers.raw],
            "server": ("test", 80),
            "client": ("test", 123),
        }
        await asyncio.wait_for(app(scope, receive, send), 3)

    asyncio.run(probe())
    assert observed.is_set(), "client disconnect did not reach the conversion worker"


def test_cancel_before_start_mid_processing_and_before_registration(setup, tmp_path, monkeypatch):
    import threading

    from minimax.audio_tools import AudioToolsCancelled

    _, _, service = setup
    source = wav_fixture(tmp_path / "source.wav")
    cancelled = threading.Event()
    cancelled.set()
    with source.open("rb") as stream, pytest.raises(AudioToolsCancelled):
        AudioTools(service).convert(stream, source.name, cancel_event=cancelled)
    assert list(service.roots["input"].iterdir()) == []

    cancelled.clear()
    original_run = AudioTools._run

    def cancel_after_decode(*args, **kwargs):
        original_run(*args, **kwargs)
        cancelled.set()

    with monkeypatch.context() as patch:
        patch.setattr(AudioTools, "_run", staticmethod(cancel_after_decode))
        with source.open("rb") as stream, pytest.raises(AudioToolsCancelled):
            AudioTools(service).convert(stream, source.name, cancel_event=cancelled)
    assert list(service.roots["input"].iterdir()) == []

    cancelled.clear()
    real_lock = service.lock

    class CancelOnLock:
        def __enter__(self):
            real_lock.acquire()
            cancelled.set()

        def __exit__(self, *args):
            real_lock.release()

    with monkeypatch.context() as patch:
        patch.setattr(service, "lock", CancelOnLock())
        with source.open("rb") as stream, pytest.raises(AudioToolsCancelled):
            AudioTools(service).convert(stream, source.name, cancel_event=cancelled)
    assert list(service.roots["input"].iterdir()) == []
    assert service.unused_uploads() == []


def test_real_ffmpeg_cancel_and_timeout_reap_process(monkeypatch):
    import threading

    from minimax.audio_tools import AudioToolsCancelled

    original_popen = subprocess.Popen
    processes = []

    def track_process(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", track_process)
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-re",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440",
        "-t",
        "60",
        "-f",
        "null",
        "-",
    ]
    cancelled = threading.Event()
    timer = threading.Timer(0.15, cancelled.set)
    timer.start()
    try:
        with pytest.raises(AudioToolsCancelled):
            AudioTools._process(command, timeout=5, cancel_event=cancelled)
    finally:
        timer.join()
    assert processes[-1].poll() is not None
    with pytest.raises(subprocess.TimeoutExpired):
        AudioTools._process(command, timeout=0.1)
    assert processes[-1].poll() is not None


def test_asgi_repeated_cancellation_waits_for_worker_before_closing_upload(setup, monkeypatch):
    import asyncio
    import threading
    import time

    import httpx
    from fastapi import FastAPI

    from minimax.audio_tools_routes import register_audio_tools_routes

    _, _, service = setup
    started, finished = threading.Event(), threading.Event()
    uploads = []

    def conversion(self, stream, filename, *, cancel_event=None):
        uploads.append(stream)
        started.set()
        assert cancel_event.wait(2)
        time.sleep(0.15)
        assert not stream.closed
        finished.set()
        raise ValueError("cancelled")

    monkeypatch.setattr(AudioTools, "convert", conversion)
    app = FastAPI()
    register_audio_tools_routes(app, service)
    request = httpx.Request(
        "POST", "http://test/api/audio/tools/convert", files={"file": ("a.wav", b"fixture")}
    )
    body = request.read()

    async def probe():
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(100)

        async def send(message):
            pass

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/audio/tools/convert",
            "raw_path": b"/api/audio/tools/convert",
            "query_string": b"",
            "headers": [(key.lower(), value) for key, value in request.headers.raw],
            "server": ("test", 80),
            "client": ("test", 123),
        }
        task = asyncio.create_task(app(scope, receive, send))
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(probe())
    assert finished.is_set()
    assert uploads[0].closed
