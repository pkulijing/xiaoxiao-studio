import copy
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_audio import audio as audio
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


@pytest.fixture
def h3(setup, audio, monkeypatch):
    config, fake, service = setup
    caps = [
        {"id": name, "available": True, "capabilities": {"max_seconds": limit}}
        for name, limit in [("soulx", 60), ("h3", 20)]
    ]
    monkeypatch.setattr("minimax.mobile_lip_sync.lip_sync_models", lambda *a: copy.deepcopy(caps))

    def prepare(source, destination, **kwargs):
        assert kwargs["max_duration"] == 20
        destination.write_bytes(source.read_bytes())
        return audio

    monkeypatch.setattr("minimax.mobile_h3_talking.AudioMedia.prepare", prepare)
    monkeypatch.setattr(
        "minimax.mobile_service.MediaProbe.video", lambda *a, **kw: (512, 512, audio.duration)
    )

    def finish(raw, sound, destination, geometry, seconds):
        assert raw.read_bytes() == b"raw-video"
        destination.write_bytes(b"final-video")

    monkeypatch.setattr("minimax.mobile_h3_talking.H3TalkingMedia.finish", finish)
    picture = service.upload(image_bytes((128, 128)), "portrait.png")
    sound = service.upload(b"audio", "speech.wav")
    payload = job_payload(
        workflow="lip_sync",
        lip_sync_model="h3",
        target_id=picture["id"],
        reference_id=sound["id"],
        prompt="抬手自然解释",
        seed=42,
    )
    yield config, fake, service, payload, caps
    service.close()


def complete(config, fake, service, job):
    folder = service.roots["output"] / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "h3_raw_00001_.mp4").write_bytes(b"raw-video")
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "92": {
                "images": [
                    {
                        "type": "output",
                        "subfolder": "minimax-mobile/" + job["id"],
                        "filename": "h3_raw_00001_.mp4",
                    }
                ]
            }
        },
    }
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    return service.get_job(job["id"])


def test_h3_main_lifecycle_idempotency_persistence_and_recovery(h3):
    config, fake, service, payload, _ = h3
    job = service.submit(payload)
    assert job["lip_sync_model"] == "h3" and job["seed"] == 42
    assert job["prompt"] == "抬手自然解释"
    assert job["status"] == "queued"
    assert len(service.submit(payload)["inputs"]) == 2
    assert len(fake.sent) == 1 and fake.sent[0]["prompt_id"] == job["id"]
    assert fake.sent[0]["prompt"]["32"]["inputs"]["audio"] == ["31", 0]
    waiting = service.submit(job_payload())
    assert waiting["status"] == "waiting"
    assert len(fake.sent) == 1
    service.task_queue.cancel(waiting["id"])
    with pytest.raises(ValueError):
        service.lip_sync.release()
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["status"] == "queued"
    result = complete(config, fake, restored, job)
    assert result["status"] == "completed"
    assert restored.file_path(result["outputs"][0]["id"]).read_bytes() == b"final-video"
    assert not (service.roots["input"] / job["id"]).exists()
    assert not (service.roots["output"] / job["id"] / "h3_raw_00001_.mp4").exists()
    assert restored.file_path(payload["target_id"]).is_file()
    restored.close()


@pytest.mark.parametrize("seconds,frames", [(15.6, 379), (20, 481)])
def test_h3_extended_audio_submits_and_collects_without_truncation(h3, audio, seconds, frames):
    config, fake, service, payload, _ = h3
    audio.duration = seconds
    job = service.submit(payload)
    assert job["seconds"] == seconds
    assert fake.sent[0]["prompt"]["104"]["inputs"]["length"] == frames
    result = complete(config, fake, service, job)
    assert result["status"] == "completed"
    assert service.file_path(result["outputs"][0]["id"]).read_bytes() == b"final-video"


@pytest.mark.parametrize("case", ["too_long", "model", "unavailable", "seed"])
def test_h3_rejects_before_registering_or_submitting(h3, audio, case):
    _, fake, service, payload, caps = h3
    if case == "too_long":
        audio.duration = 20.01
    elif case == "model":
        payload["lip_sync_model"] = "unknown"
    elif case == "unavailable":
        caps[1]["available"] = False
    elif case == "seed":
        payload["seed"] = -1
    before = len(service.list_jobs())
    with pytest.raises(ValueError):
        service.submit(payload)
    assert len(service.list_jobs()) == before


@pytest.mark.parametrize("external", [False, True])
def test_h3_waits_for_existing_tasks_before_preparing(h3, external):
    _, fake, service, payload, _ = h3
    if external:
        fake.queue["queue_running"] = [[0, "external-id"]]
    else:
        service.submit(job_payload())
    before = len(fake.sent)
    job = service.submit(payload)
    assert job["status"] == "waiting"
    assert len(job["inputs"]) == 2
    assert job["graph"] == {}
    assert not (service.roots["input"] / job["id"]).exists()
    assert len(fake.sent) == before
    service.task_queue.cancel(job["id"])


def test_h3_uncertain_submission_is_not_resent_or_failed_on_restart(h3, monkeypatch):
    config, fake, service, payload, _ = h3
    request = fake.request

    def uncertain(method, path, body=None):
        if path == "/prompt":
            request(method, path, body)
            raise httpx.ReadTimeout("response lost")
        return request(method, path, body)

    monkeypatch.setattr(fake, "request", uncertain)
    job = service.submit(payload)
    assert job["status"] == "unknown"
    assert service.submit(payload)["id"] == job["id"]
    restored = MobileService(config, fake)
    restored.refresh()
    assert restored.get_job(job["id"])["status"] == "queued"
    assert len(fake.sent) == 1
    restored.close()


def test_hidden_h3_completion_deletes_outputs_and_protects_original_inputs(h3):
    config, fake, service, payload, _ = h3
    job = service.submit(payload)
    assert service.delete_jobs([job["id"]])["results"][0]["pending"]
    complete(config, fake, service, job)
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"
    assert service.file_path(payload["target_id"]).is_file()


def test_h3_http_model_list_submission_and_download(h3, monkeypatch):
    config, fake, service, payload, _ = h3
    monkeypatch.setattr("minimax.mobile_app.MobileService", lambda *args: service)
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.get("/api/lip-sync/models").status_code == 401
        login = client.post("/api/login", json={"password": config.password}).json()
        headers = {"x-csrf-token": login["csrf_token"]}
        assert [m["id"] for m in client.get("/api/lip-sync/models").json()["models"]] == [
            "soulx",
            "h3",
        ]
        assert client.post("/api/jobs", json=payload).status_code == 403
        response = client.post("/api/jobs", json=payload, headers=headers)
        assert response.status_code == 200
        assert response.json()["lip_sync_model"] == "h3"
        complete(config, fake, service, response.json())
        result = client.get("/api/jobs/" + payload["id"]).json()
        assert result["status"] == "completed"
        assert client.get("/api/files/" + result["outputs"][0]["id"]).content == b"final-video"
    monkeypatch.setattr(service, "close", lambda: None)


@pytest.mark.parametrize(
    "error",
    [subprocess.CalledProcessError(1, ["ffmpeg"]), subprocess.TimeoutExpired(["ffmpeg"], 120)],
)
def test_h3_media_process_failure_is_terminal_and_polling_remains_usable(h3, monkeypatch, error):
    config, fake, service, payload, _ = h3

    def fail(*args):
        raise error

    monkeypatch.setattr("minimax.mobile_h3_talking.H3TalkingMedia.finish", fail)
    job = service.submit(payload)
    result = complete(config, fake, service, job)
    assert result["status"] == "failed"
    assert "H3" in result["error"]
    assert result["prepared_reclaimed"] is True
    assert not service.lip_sync.busy
    assert service.submit(job_payload())["status"] == "queued"
