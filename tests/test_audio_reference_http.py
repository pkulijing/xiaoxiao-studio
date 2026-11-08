import io
import math
import struct
import wave

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup


def recording():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        handle.writeframes(
            b"".join(
                struct.pack("<h", int(3000 * math.sin(i * 2 * math.pi * 440 / 8000)))
                for i in range(64000)
            )
        )
    return buffer.getvalue()


def test_authenticated_reference_import_and_local_preview_policy(setup):
    config, gateway, _ = setup
    with TestClient(
        create_app(config, gateway, poll=False), base_url="http://testserver"
    ) as client:
        denied = client.post("/api/audio/reference")
        assert denied.status_code == 401
        login = client.post("/api/login", json={"password": config.password})
        client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        response = client.post(
            "/api/audio/reference",
            data={"start": "1", "end": "6"},
            files={"file": ("recording.wav", recording(), "audio/wav")},
        )
        assert response.status_code == 200, response.text
        assert response.json()["duration"] == 5
        assert response.json()["media_type"] == "audio/wav"
        assert "media-src 'self' blob:" in response.headers["content-security-policy"]


def test_chunked_reference_upload_limit_precedes_route(setup, monkeypatch):
    from minimax.audio_reference import AudioReference

    config, gateway, _ = setup
    monkeypatch.setattr(AudioReference, "MAX_BYTES", 1024)
    monkeypatch.setattr(
        AudioReference,
        "create",
        lambda *args: (_ for _ in ()).throw(AssertionError("route must not run")),
    )
    with TestClient(
        create_app(config, gateway, poll=False), base_url="http://testserver"
    ) as client:
        login = client.post("/api/login", json={"password": config.password})
        client.headers.update(
            {
                "X-CSRF-Token": login.json()["csrf_token"],
                "Content-Type": "multipart/form-data; boundary=test",
            }
        )

        def chunks():
            yield b'--test\r\nContent-Disposition: form-data; name="file"; filename="large.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n'
            for _ in range(30):
                yield b"x" * 4096
            yield b"\r\n--test--\r\n"

        response = client.post("/api/audio/reference", content=chunks())
        assert response.status_code == 413
