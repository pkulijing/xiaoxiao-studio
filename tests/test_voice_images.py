import threading
import time
from uuid import uuid4

import pytest
from PIL import Image

from minimax.voice_calls import VoiceCalls
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup
from tests.test_voice_calls import Runner, until


class Backend:
    entered = threading.Event()
    release = threading.Event()
    closed = False

    def __init__(self, repo, folder, image):
        self.folder = folder

    def generate(self, task_id, prompt, check):
        self.entered.set()
        assert self.release.wait(3)
        check()
        path = self.folder / "test.png"
        Image.new("RGB", (64, 64), "blue").save(path)
        return path

    def close(self):
        self.closed = True
        self.release.set()


def test_agent_controller_owns_image_reference_and_async_output(setup, monkeypatch):
    _, _, service = setup
    runner = Runner()
    monkeypatch.setattr("minimax.voice_images.VoiceImageBackend", Backend)
    Backend.entered.clear()
    Backend.release.clear()
    image = service.upload(image_bytes(), "role.png")
    manager = VoiceCalls(service, runner_factory=lambda _: runner)
    service.voice_calls = manager
    call = manager.start(
        {
            "id": str(uuid4()),
            "persona": "朋友",
            "instruct": "女声",
            "image_agent": True,
            "avatar_id": image["id"],
        }
    )
    try:
        until(call, "phase")
        # 等待真正就绪，不能把 loading phase 当作完成。
        deadline = time.monotonic() + 2
        while not call.ready and time.monotonic() < deadline:
            time.sleep(0.01)
        assert call.ready
        call.latest = str(uuid4())
        receipt = call.images.submit(call.latest, "穿蓝毛衣", lambda: None)
        assert receipt["status"] == "queued"
        assert Backend.entered.wait(1)
        assert call.images.submit(call.latest, "第二张", lambda: None)["status"] == "busy"
        assert service.delete_assets([image["id"]])["results"][0]["deleted"] is False
        Backend.release.set()
        assert call.images.wait(2)
        job = service.get_job(call.job_id)
        assert job["image_tasks"][0]["status"] == "completed"
        file_id = job["image_tasks"][0]["file_id"]
        assert next(f for f in job["outputs"] if f["id"] == file_id)["media_type"] == "image/png"
        assert service.file_path(file_id).is_file()
    finally:
        manager.close()
        service.close()


def test_agent_requires_a_real_image_before_creating_job(setup):
    _, _, service = setup
    manager = VoiceCalls(service, runner_factory=lambda _: Runner())
    with pytest.raises((ValueError, KeyError)):
        manager.start({"id": str(uuid4()), "instruct": "女声", "image_agent": True})
    assert service.active_jobs() == []
    service.close()


def test_hangup_cancels_inflight_image_without_registering_late_result(setup, monkeypatch):
    _, _, service = setup
    Backend.entered.clear()
    Backend.release.clear()
    monkeypatch.setattr("minimax.voice_images.VoiceImageBackend", Backend)
    image = service.upload(image_bytes(), "avatar.png")
    manager = VoiceCalls(service, runner_factory=lambda _: Runner())
    service.voice_calls = manager
    call = manager.start(
        {"id": str(uuid4()), "instruct": "女声", "image_agent": True, "avatar_id": image["id"]}
    )
    try:
        until(call, "phase")
        assert call.ready
        call.latest = str(uuid4())
        call.images.submit(call.latest, "蓝毛衣", lambda: None)
        assert Backend.entered.wait(1)
        call.end()
        call.wait()
        job = service.get_job(call.job_id)
        assert job["status"] == "completed"
        assert job["image_tasks"][0]["status"] == "cancelled"
        assert not job["outputs"]
        assert not call.images.thread.is_alive()
    finally:
        manager.close()
        service.close()


def test_old_turn_cannot_submit_a_late_image_after_barge_in(setup, monkeypatch):
    _, _, service = setup
    monkeypatch.setattr("minimax.voice_images.VoiceImageBackend", Backend)
    image = service.upload(image_bytes(), "avatar.png")
    manager = VoiceCalls(service, runner_factory=lambda _: Runner())
    service.voice_calls = manager
    call = manager.start(
        {"id": str(uuid4()), "instruct": "女声", "image_agent": True, "avatar_id": image["id"]}
    )
    try:
        until(call, "phase")
        call.latest = "new-turn"
        with pytest.raises(InterruptedError):
            call.images.submit("old-turn", "蓝毛衣", lambda: None)
        assert not service.get_job(call.job_id)["image_tasks"]
    finally:
        manager.close()
        service.close()
