"""参考音转写的进程边界及任务自动补稿。"""

import json
import subprocess
from types import SimpleNamespace

import pytest

from minimax.audio_transcriber import AudioTranscriber
from tests.test_mobile_audio import audio as audio
from tests.test_mobile_service import job_payload
from tests.test_mobile_service import setup as setup


def test_transcriber_cpu_offline_timeout_and_empty_rejection(tmp_path, monkeypatch):
    monkeypatch.setattr("minimax.audio_transcriber.main_checkout", lambda root: tmp_path)
    worker = tmp_path / "scripts/audio_transcribe_worker.py"
    worker.parent.mkdir()
    worker.write_text("")
    python = tmp_path / "third_party/MeanVC2/.venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    (tmp_path / "models/audio/asr/whisper-base").mkdir(parents=True)
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout=json.dumps({"text": "hello there"}), stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    transcriber = AudioTranscriber(tmp_path)
    assert transcriber.transcribe(tmp_path / "audio.wav") == "hello there"
    options = calls[0][1]
    assert options["env"]["CUDA_VISIBLE_DEVICES"] == ""
    assert options["env"]["HF_HUB_OFFLINE"] == "1"
    assert options["timeout"] == 180
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout='{"text":" "}', stderr="")
    )
    with pytest.raises(ValueError, match="没有识别"):
        transcriber.transcribe(tmp_path / "audio.wav")


def test_service_transcript_cache_hash_and_failure_retry(setup, audio, monkeypatch):
    _, _, service = setup
    item = service.upload(b"audio", "reference.wav")
    calls = []

    def recognize(path):
        assert not service.lock._is_owned()
        calls.append(path)
        return "recognized words"

    monkeypatch.setattr(service.transcriber, "transcribe", recognize)
    assert service.transcript(item["id"]) == {"text": "recognized words"}
    assert service.transcript(item["id"]) == {"text": "recognized words"}
    assert len(calls) == 1
    service.file_path(item["id"]).write_bytes(b"changed")
    assert service.transcript(item["id"])["text"] == "recognized words"
    assert len(calls) == 2
    service.file_path(item["id"]).write_bytes(b"changed again")
    monkeypatch.setattr(
        service.transcriber,
        "transcribe",
        lambda path: (_ for _ in ()).throw(ValueError("retry ASR")),
    )
    with pytest.raises(ValueError, match="retry ASR"):
        service.transcript(item["id"])
    monkeypatch.setattr(service.transcriber, "transcribe", recognize)
    assert service.transcript(item["id"])["text"] == "recognized words"


def test_tts_fills_transcript_but_voice_conversion_does_not(setup, audio, monkeypatch):
    _, fake, service = setup
    reference = service.upload(b"audio", "ref.wav")
    calls = []
    monkeypatch.setattr(
        service.transcriber,
        "transcribe",
        lambda path: calls.append(path) or "actual reference text",
    )
    job = service.submit(
        job_payload(workflow="tts", audio_model="breeze2", reference_id=reference["id"])
    )
    assert job["reference_text"] == "actual reference text"
    assert fake.sent[-1]["prompt"]["audio"]["inputs"]["reference_text"] == "actual reference text"
    service.submit(
        job_payload(
            workflow="voice_convert",
            audio_model="meanvc2",
            target_id=reference["id"],
            reference_id=reference["id"],
        )
    )
    assert len(calls) == 1


def test_timeout_and_cpu_concurrency_are_clear_retryable_errors(tmp_path, monkeypatch):
    import minimax.audio_transcriber as module

    monkeypatch.setattr(module, "main_checkout", lambda root: tmp_path)
    for name in ("scripts/audio_transcribe_worker.py", "third_party/MeanVC2/.venv/bin/python"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    (tmp_path / "models/audio/asr/whisper-base").mkdir(parents=True)
    transcriber = AudioTranscriber(tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired("asr", 180)),
    )
    with pytest.raises(ValueError, match="超时"):
        transcriber.transcribe(tmp_path / "source.wav")
    monkeypatch.setattr(
        module.AudioTranscriber, "_slot", SimpleNamespace(acquire=lambda timeout: False)
    )
    with pytest.raises(ValueError, match="另一段"):
        transcriber.transcribe(tmp_path / "source.wav")


def test_deleted_audio_during_asr_does_not_publish_stale_cache(setup, audio, monkeypatch):
    _, _, service = setup
    item = service.upload(b"audio", "reference.wav")

    def recognize(snapshot):
        assert snapshot.read_bytes() == b"normalized-wav"
        assert service.delete_assets([item["id"]])["results"][0]["deleted"]
        assert snapshot.is_file()
        return "recognized text"

    monkeypatch.setattr(service.transcriber, "transcribe", recognize)
    with pytest.raises(KeyError):
        service.transcript(item["id"])
    assert service.db.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0] == 0


def test_transcript_api_auth_csrf_and_audio_identity(setup, audio, monkeypatch):
    from fastapi.testclient import TestClient

    from minimax.mobile_app import create_app
    from tests.test_mobile_service import image_bytes

    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.post("/api/files/missing/transcript").status_code == 401
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        service = client.app.state.service
        monkeypatch.setattr(service.transcriber, "transcribe", lambda path: "automatic transcript")
        item = service.upload(b"audio", "reference.wav")
        url = f"/api/files/{item['id']}/transcript"
        assert client.post(url).status_code == 403
        headers = {"X-CSRF-Token": csrf}
        assert client.post(url, headers=headers).json() == {"text": "automatic transcript"}
        photo = service.upload(image_bytes(), "photo.png")
        assert (
            client.post(f"/api/files/{photo['id']}/transcript", headers=headers).status_code == 409
        )
