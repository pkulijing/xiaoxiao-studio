"""Long source uploads retain authentication and short-reference boundaries."""

import io
import struct
import wave

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import job_payload
from tests.test_mobile_service import setup as setup


def recording(seconds=300, rate=8000):
    result = io.BytesIO()
    with wave.open(result, "wb") as handle:
        handle.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        handle.writeframes(struct.pack("<h", 1000) * (rate * seconds))
    return result.getvalue()


def test_long_source_upload_reuse_and_reference_role_guard(setup, monkeypatch):
    _, _, service = setup
    monkeypatch.setattr(service.workflows, "build", lambda workflow, **kw: {})
    source = service.upload_audio_source(io.BytesIO(recording()), "long.wav")
    assert source["duration"] == 300
    assert service.reuse(source["id"], media_type="audio") == source
    reference = service.upload(recording(2), "short.wav")
    job = service.submit(
        job_payload(workflow="voice_convert", target_id=source["id"], reference_id=reference["id"])
    )
    assert job["source_duration"] == 300
    with pytest.raises(ValueError, match="90"):
        service.submit(
            job_payload(
                workflow="voice_convert", target_id=reference["id"], reference_id=source["id"]
            )
        )
    with pytest.raises(ValueError, match="90"):
        service.submit(
            job_payload(workflow="tts", reference_id=source["id"], reference_text="test")
        )


def test_source_upload_auth_csrf_and_size_boundaries(setup, monkeypatch):
    config, gateway, _ = setup
    config.max_bytes = 1024
    with TestClient(create_app(config, gateway, poll=False)) as client:
        assert client.post("/api/audio/source").status_code == 401
        token = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        assert client.post("/api/audio/source").status_code == 403
        headers = {"X-CSRF-Token": token}
        assert (
            client.post(
                "/api/audio/source", headers={**headers, "Origin": "http://evil.test"}
            ).status_code
            == 403
        )
        result = client.post(
            "/api/audio/source", headers=headers, files={"file": ("source.wav", recording(2))}
        )
        assert result.status_code == 200, result.text
        assert result.json()["duration"] == 2
        assert (
            client.post(
                "/api/files", headers=headers, files={"file": ("source.wav", recording(2))}
            ).status_code
            == 409
        )
        monkeypatch.setattr(client.app.state.service, "MAX_AUDIO_SOURCE_BYTES", 1024)
        result = client.post(
            "/api/audio/source", headers=headers, files={"file": ("too-big.wav", recording(2))}
        )
        assert result.status_code == 413


def test_invalid_source_cleanup_and_bounded_reads(setup, monkeypatch):
    _, _, service = setup

    class Guard(io.BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 1024 * 1024
            return super().read(size)

    before = set(service.roots["input"].iterdir())
    with pytest.raises(ValueError):
        service.upload_audio_source(Guard(b"not-wav"), "bad.wav")
    with pytest.raises(ValueError):
        service.upload_audio_source(Guard(recording(1)), "bad.mp4")
    assert set(service.roots["input"].iterdir()) == before
    monkeypatch.setattr(service, "MAX_AUDIO_SOURCE_BYTES", 1024)
    with pytest.raises(ValueError, match="200"):
        service.upload_audio_source(Guard(recording(1)), "large.wav")
    assert set(service.roots["input"].iterdir()) == before


def test_source_over_ordinary_upload_budget_is_accepted(setup):
    config, gateway, _ = setup
    data = recording(300, rate=48000)
    assert config.max_bytes < len(data) < 200 * 1024 * 1024
    with TestClient(create_app(config, gateway, poll=False)) as client:
        token = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        result = client.post(
            "/api/audio/source",
            headers={"X-CSRF-Token": token},
            files={"file": ("concert.wav", data)},
        )
        assert result.status_code == 200, result.text
        assert result.json()["duration"] == 300
        assert len(client.get("/api/files/" + result.json()["id"]).content) == 300 * 24000 * 2 + 78


def test_chunked_source_excess_stops_before_route(setup, monkeypatch):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    monkeypatch.setattr(app.state.service, "MAX_AUDIO_SOURCE_BYTES", 1024)
    monkeypatch.setattr(
        app.state.service,
        "upload_audio_source",
        lambda *args: (_ for _ in ()).throw(AssertionError("route must not run")),
    )
    with TestClient(app) as client:
        token = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]

        def chunks():
            yield b'--test\r\nContent-Disposition: form-data; name="file"; filename="long.wav"\r\n\r\n'
            for _ in range(30):
                yield b"x" * 4096
            yield b"\r\n--test--\r\n"

        result = client.post(
            "/api/audio/source",
            content=chunks(),
            headers={"X-CSRF-Token": token, "Content-Type": "multipart/form-data; boundary=test"},
        )
        assert result.status_code == 413


@pytest.mark.parametrize("output_seconds, expected_status", [(300, "completed"), (299, "failed")])
def test_long_output_lifecycle_complete_decode_download_and_reuse(
    setup, monkeypatch, output_seconds, expected_status
):
    config, gateway, service = setup
    monkeypatch.setattr(service.workflows, "build", lambda workflow, **kw: {})
    source = service.upload_audio_source(io.BytesIO(recording()), "source.wav")
    reference = service.upload(recording(2), "ref.wav")
    job = service.submit(
        job_payload(workflow="voice_convert", target_id=source["id"], reference_id=reference["id"])
    )
    directory = config.comfy_dir / "output/minimax-mobile" / job["id"]
    directory.mkdir()
    (directory / "result_00001_.wav").write_bytes(recording(output_seconds))
    gateway.records[job["id"]] = {"status": {"completed": True}, "outputs": {}}
    gateway.queue["queue_pending"] = []
    service.refresh()
    result = service.get_job(job["id"])
    assert result["status"] == expected_status, result
    if expected_status == "completed":
        output = result["outputs"][0]
        assert output["duration"] == 300
        assert service.reuse(output["id"], media_type="audio") == output
    else:
        assert "时长" in result["error"]
        assert service.delete_job_files(job["id"])["deleted"]
