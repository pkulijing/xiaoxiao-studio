import threading
import time
from uuid import uuid4

import pytest

from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup


def wait_for(service, job_id, predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        job = service.get_job(job_id)
        if predicate(job):
            return job
        threading.Event().wait(0.01)
    pytest.fail(f"会话未达到预期状态：{service.get_job(job_id)}")


@pytest.fixture
def chat(setup, monkeypatch):
    _, _, service = setup
    entered, release = threading.Event(), threading.Event()

    class Runner:
        prepared = 0
        closed = 0
        histories = []

        def require_ready(self):
            pass

        def text_source(self):
            return type("Source", (), {"available": True})()

        def prepare(self, job, image, folder, emit, check):
            self.prepared += 1
            self.folder = folder
            check()

        def answer(self, messages, emit, check, alive):
            self.histories.append(messages)
            entered.set()
            assert release.wait(3)
            alive()
            check()
            emit({"event": "text", "text": "你好，这是简短回答。"})
            path = self.folder / "answer.mp4"
            path.write_bytes(b"video")
            emit({"event": "chunk", "path": str(path), "seconds": 0.96})

        def close(self):
            self.closed += 1
            release.set()

    runner = Runner()
    service.avatar_chat._runner = runner
    monkeypatch.setattr("minimax.live_avatar.MediaProbe.video", lambda *a, **kw: (512, 512, 0.96))
    image = service.upload(image_bytes((512, 512)), "avatar.png")
    payload = {"id": str(uuid4()), "target_id": image["id"], "instruct": "清晰自然的女声"}
    yield service, payload, runner, entered, release
    release.set()
    service.close()


def start(chat):
    service, payload, *_ = chat
    job = service.avatar_chat.start(payload)
    return wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")


def test_three_turns_reuse_models_preserve_history_and_media(chat):
    service, payload, runner, entered, release = chat
    job = start(chat)
    assert service.avatar_chat.start(payload)["id"] == job["id"]
    release.set()
    for index in range(3):
        turn = {"id": str(uuid4()), "text": f"问题{index}"}
        service.avatar_chat.send(job["id"], turn)
        service.avatar_chat.send(job["id"], turn)
        job = wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")
        assert len(job["chat_turns"]) == index + 1
        assert job["chat_turns"][-1]["status"] == "completed"
    assert runner.prepared == 1 and runner.closed == 0
    assert len(runner.histories[-1]) == 5
    assert len(job["outputs"]) == 3
    assert not service.delete_assets([payload["target_id"]])["results"][0]["deleted"]
    service.refresh()
    assert not service.gateway.sent
    service.avatar_chat.end(job["id"])
    service.avatar_chat.wait()
    assert runner.closed == 1
    assert service.get_job(job["id"])["status"] == "completed"
    assert service.delete_jobs([job["id"]])["results"][0]["deleted"]
    assert service.file_path(payload["target_id"]).is_file()


def test_interrupt_discards_pending_output_and_does_not_close_models(chat):
    service, _, runner, entered, release = chat
    job = start(chat)
    first = {"id": str(uuid4()), "text": "先讲一个长故事"}
    service.avatar_chat.send(job["id"], first)
    assert entered.wait(1)
    service.avatar_chat.interrupt(job["id"], first["id"])
    release.set()
    job = wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")
    assert job["chat_turns"][0]["status"] == "interrupted"
    assert not job["outputs"] and runner.closed == 0
    second = {"id": str(uuid4()), "text": "换一个问题"}
    service.avatar_chat.send(job["id"], second)
    service.avatar_chat.interrupt(job["id"], first["id"])
    job = wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")
    assert job["chat_turns"][1]["status"] == "completed"
    assert runner.histories[-1] == [{"role": "user", "content": "换一个问题"}]
    assert runner.prepared == 1


def test_session_owns_gpu_until_ended(chat):
    service, payload, *_ = chat
    start(chat)
    for body in (
        {"id": str(uuid4()), "workflow": "moss", "prompt": "fox"},
        {
            "id": str(uuid4()),
            "workflow": "live_avatar",
            "target_id": payload["target_id"],
            "prompt": "hi",
            "instruct": "voice",
        },
    ):
        with pytest.raises(ValueError):
            service.submit(body)


def test_restart_never_replays_chat(chat, setup):
    service, _, runner, *_ = chat
    job = start(chat)
    config, comfy, _ = setup
    restored = MobileService(config, comfy)
    assert restored.get_job(job["id"])["status"] == "failed"
    assert restored.get_job(job["id"])["chat_phase"] == "interrupted"
    restored.close()


def test_busy_turn_and_mismatched_id_cannot_duplicate_or_overwrite(chat):
    service, _, _, entered, release = chat
    job = start(chat)
    turn = {"id": str(uuid4()), "text": "你好"}
    service.avatar_chat.send(job["id"], turn)
    assert entered.wait(1)
    with pytest.raises(ValueError):
        service.avatar_chat.send(job["id"], {**turn, "text": "换内容"})
    with pytest.raises(ValueError):
        service.avatar_chat.send(job["id"], {"id": str(uuid4()), "text": "不要并发"})
    release.set()


def test_idle_and_total_timeout_are_explicit_clock_inputs(chat, setup):
    service, _, runner, *_ = chat
    job = start(chat)
    config, _, _ = setup
    config.monotonic = lambda: 1601
    service.avatar_chat.wake.set()
    service.avatar_chat.wait()
    assert service.get_job(job["id"])["status"] == "completed"
    assert runner.closed == 1


@pytest.mark.parametrize("text", ["", " ", "字" * 501])
def test_invalid_text_never_starts_llm(chat, text):
    service, _, runner, *_ = chat
    job = start(chat)
    with pytest.raises(ValueError):
        service.avatar_chat.send(job["id"], {"id": str(uuid4()), "text": text})
    assert not runner.histories
