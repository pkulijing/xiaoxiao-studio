"""主站对口型任务的持久化、认证和运行生命周期。"""

import threading

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_audio import audio as audio
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


@pytest.fixture
def lip(setup, audio, monkeypatch):
    _, _, service = setup
    entered, proceed = threading.Event(), threading.Event()
    calls = []
    monkeypatch.setattr(
        "minimax.mobile_lip_sync.lip_sync_models",
        lambda *args: [
            {"id": "soulx", "available": True, "capabilities": {"max_seconds": 60}},
            {"id": "h3", "available": True, "capabilities": {"max_seconds": 20}},
        ],
    )

    def run(image, source, output):
        calls.append((image, source))
        entered.set()
        assert proceed.wait(5)
        output.mkdir()
        result = output / "video.mp4"
        result.write_bytes(b"video")
        return result

    monkeypatch.setattr(service.lip_sync.runner, "run", run)
    monkeypatch.setattr(
        "minimax.mobile_service.MediaProbe.video", lambda path, **kwargs: (512, 512, 2.0)
    )
    picture = service.upload(image_bytes((128, 128)), "portrait.png")
    sound = service.upload(b"audio", "speech.wav")
    payload = job_payload(workflow="lip_sync", target_id=picture["id"], reference_id=sound["id"])
    yield service, payload, entered, proceed, calls
    proceed.set()
    service.close()


def test_main_job_lifecycle_idempotency_deletion_and_recovery(lip, setup):
    service, payload, entered, proceed, calls = lip
    config, fake, _ = setup
    job = service.submit(payload)
    assert entered.wait(2)
    assert job["status"] in {"queued", "running"}
    assert len(service.submit(payload)["inputs"]) == 2
    service.refresh()
    assert service.get_job(job["id"])["status"] == "running"
    assert not fake.sent
    for body in ({**payload, "id": job_payload()["id"]}, job_payload()):
        waiting = service.submit(body)
        assert waiting["status"] == "waiting"
        assert len(calls) == 1 and not fake.sent
        service.task_queue.cancel(waiting["id"])
    with pytest.raises(ValueError, match="对口型"):
        service.lip_sync.release()
    assert service.delete_assets([payload["target_id"]])["results"][0]["deleted"] is False
    proceed.set()
    service.lip_sync.wait()
    result = service.get_job(job["id"])
    assert result["status"] == "completed"
    assert result["seconds"] == 2.0
    output = result["outputs"][0]
    assert output["media_type"] == "video/mp4"
    assert service.file_path(output["id"]).read_bytes() == b"video"
    assert len(calls) == 1
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["status"] == "completed"
    restored.close()
    assert service.delete_jobs([job["id"]])["results"][0]["deleted"]
    assert service.file_path(payload["target_id"]).is_file()


def test_hidden_running_job_is_cleaned_after_completion(lip):
    service, payload, entered, proceed, _ = lip
    job = service.submit(payload)
    assert entered.wait(2)
    assert service.delete_jobs([job["id"]])["results"][0]["pending"]
    proceed.set()
    service.lip_sync.wait()
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"


@pytest.mark.parametrize("bad", ["missing", "wrong_type", "too_long", "too_small"])
def test_invalid_inputs_rejected_before_launch(lip, audio, bad):
    service, payload, _, _, calls = lip
    if bad == "missing":
        payload["reference_id"] = None
    elif bad == "wrong_type":
        payload["reference_id"] = payload["target_id"]
    elif bad == "too_small":
        payload["target_id"] = service.upload(image_bytes(), "small.png")["id"]
    else:
        audio.duration = 60.01
    with pytest.raises(ValueError):
        service.submit(payload)
    assert calls == []
    assert service.list_jobs() == []


def test_failed_generation_and_stale_restart(lip, setup, monkeypatch):
    service, payload, _, _, _ = lip

    def fail(*args):
        raise RuntimeError("检测不到人脸")

    monkeypatch.setattr(service.lip_sync.runner, "run", fail)
    job = service.submit(payload)
    service.lip_sync.wait()
    assert service.get_job(job["id"])["status"] == "failed"
    assert "人脸" in service.get_job(job["id"])["error"]
    current = service.get_job(job["id"])
    current["status"] = "running"
    service._save(current)
    config, fake, _ = setup
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["status"] == "failed"
    restored.close()


def test_main_routes_authentication_and_csrf(setup, monkeypatch):
    config, fake, _ = setup
    app = create_app(config, fake, poll=False)
    with TestClient(app) as client:
        assert client.post("/api/lip-sync/release").status_code == 401
        login = client.post("/api/login", json={"password": config.password}).json()
        assert client.post("/api/lip-sync/release").status_code == 403
        released = []
        monkeypatch.setattr(
            app.state.service.lip_sync.runner, "release", lambda: released.append(1)
        )
        response = client.post(
            "/api/lip-sync/release", headers={"x-csrf-token": login["csrf_token"]}
        )
        assert response.status_code == 200
        assert released == []  # 没有已加载worker时重复释放应为空操作
        assert response.json()["gpu"]["state"] == "idle"


def test_main_http_submit_and_download(lip, setup, monkeypatch):
    service, payload, _, proceed, _ = lip
    config, fake, _ = setup
    # 测试实际路由装配，但复用本测试已隔离的 service 与 runner。
    monkeypatch.setattr("minimax.mobile_app.MobileService", lambda *args: service)
    with TestClient(create_app(config, fake, poll=False)) as client:
        login = client.post("/api/login", json={"password": config.password}).json()
        headers = {"x-csrf-token": login["csrf_token"]}
        assert client.post("/api/jobs", json=payload).status_code == 403
        response = client.post("/api/jobs", json=payload, headers=headers)
        assert response.status_code == 200
        proceed.set()
        service.lip_sync.wait()
        result = client.get("/api/jobs/" + payload["id"]).json()
        assert result["status"] == "completed"
        video = client.get("/api/files/" + result["outputs"][0]["id"])
        assert video.status_code == 200
        assert video.headers["content-type"] == "video/mp4"
        assert video.content == b"video"
    # TestClient lifespan 已关闭；fixture 不再关闭同一个 SQLite 连接。
    monkeypatch.setattr(service, "close", lambda: None)


def test_lip_sync_waits_for_existing_comfy_jobs(lip):
    service, payload, _, _, calls = lip
    service.submit(job_payload())
    waiting = service.submit(payload)
    assert waiting["status"] == "waiting"
    assert len(waiting["inputs"]) == 2
    assert calls == []


@pytest.mark.parametrize(
    "source,expected", [((1600, 900), (1024, 576)), ((900, 1600), (576, 1024))]
)
def test_main_job_stores_and_validates_current_input_dimensions(lip, monkeypatch, source, expected):
    service, payload, entered, proceed, _ = lip
    picture = service.upload(image_bytes(source), "wide.png")
    payload["target_id"] = picture["id"]
    monkeypatch.setattr(
        "minimax.mobile_service.MediaProbe.video", lambda path, **kwargs: (*expected, 2.0)
    )
    job = service.submit(payload)
    assert entered.wait(2)
    assert (job["output_width"], job["output_height"]) == expected
    proceed.set()
    service.lip_sync.wait()
    result = service.get_job(job["id"])
    assert result["status"] == "completed"
    assert (result["outputs"][0]["width"], result["outputs"][0]["height"]) == expected
