import io
import threading
import wave
from types import SimpleNamespace
from uuid import uuid4

import pytest

from minimax.voice_calls import VoiceCalls
from tests.test_avatar_chat import chat as chat
from tests.test_avatar_chat import wait_for
from tests.test_live_avatar import live as live
from tests.test_long_video import long_video as long_video
from tests.test_mobile_service import setup as setup
from tests.test_voice_calls import Runner, until


@pytest.fixture
def resumed(setup):
    _, gateway, service = setup
    runners = []

    def factory(_):
        value = Runner()
        runners.append(value)
        return value

    manager = VoiceCalls(service, runner_factory=factory)
    service.voice_calls = manager
    call = manager.start({"id": str(uuid4()), "persona": "朋友", "instruct": "女声"})
    try:
        until(call, "phase")
        lease = call.attach()
        yield service, gateway, manager, call, lease, runners
    finally:
        manager.close()
        service.close()


def test_detach_and_resume_reuses_worker_and_fences_old_socket(resumed):
    service, _, manager, call, lease, runners = resumed
    call.control({"type": "text", "id": str(uuid4()), "text": "我叫小明"}, lease=lease)
    until(call, "turn_end")
    call.detach(lease)
    assert not runners[0].closed
    assert call.events.empty()
    assert service.get_job(call.job_id)["voice_state"] == "paused"
    again, fresh = manager.connect({"type": "resume", "id": call.job_id})
    assert again is call and fresh > lease
    assert len(runners) == 1
    call.detach(lease)
    call.control({"type": "end"}, lease=lease)
    assert call.connected(fresh)
    assert not call.stop.is_set()
    with pytest.raises(InterruptedError):
        call.feed(b"\0\0" * 100, lease=lease)


def test_cold_resume_keeps_same_job_history_and_original_configuration(resumed):
    service, _, manager, call, lease, runners = resumed
    call.control({"type": "text", "id": str(uuid4()), "text": "我叫小明"}, lease=lease)
    until(call, "turn_end")
    turn = service.get_job(call.job_id)["chat_turns"][-1]
    call.control(
        {"type": "played", "turn_id": turn["id"], "samples": turn["generated_samples"]}, lease=lease
    )
    call.end()
    call.wait()
    before = service.get_job(call.job_id)
    new, _ = manager.connect({"type": "resume", "id": call.job_id, "persona": "不应覆盖"})
    until(new, "phase")
    after = service.get_job(call.job_id)
    assert len(runners) == 2 and new is not call
    assert after["id"] == before["id"] and after["persona"] == "朋友"
    assert after["chat_turns"] == before["chat_turns"]
    assert len(service.list_jobs()) == 1


@pytest.mark.parametrize("workflow", ["moss", "h3_image"])
def test_new_gpu_task_yields_idle_paused_models_before_submit(resumed, workflow):
    service, gateway, manager, call, lease, runners = resumed
    call.detach(lease)
    original = gateway.request

    def request(method, path, payload=None):
        if path == "/prompt":
            assert runners[0].closed and not call.thread.is_alive()
        return original(method, path, payload)

    gateway.request = request
    new = service.submit({"id": str(uuid4()), "workflow": workflow, "prompt": "red fox"})
    assert new["status"] in service.ACTIVE
    assert service.get_job(call.job_id)["status"] == "paused"
    with pytest.raises(ValueError, match="任务|显卡|GPU"):
        manager.connect({"type": "resume", "id": call.job_id})
    assert len(runners) == 1


def test_bad_new_request_does_not_evict_paused_model(resumed):
    service, _, _, call, lease, runners = resumed
    call.detach(lease)
    with pytest.raises(ValueError):
        service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": ""})
    assert not runners[0].closed
    assert call.thread.is_alive()


def test_paused_image_task_is_not_silently_preempted(resumed):
    service, _, _, call, lease, runners = resumed
    call.images = SimpleNamespace(
        thread=SimpleNamespace(is_alive=lambda: True), stop=lambda: None, close=lambda: None
    )
    call.detach(lease)
    waiting = service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": "fox"})
    assert waiting["status"] == "waiting"
    assert not runners[0].closed
    assert call.thread.is_alive()


def test_paused_deadline_uses_explicit_clock_and_keeps_history(resumed):
    service, _, _, call, lease, runners = resumed
    clock = [1000.0]
    service.config.monotonic = lambda: clock[0]
    call.detach(lease)
    service.gpu.tick()
    clock[0] += 299
    service.gpu.tick()
    assert not runners[0].closed
    clock[0] += 1
    service.gpu.tick()
    call.wait()
    assert runners[0].closed
    job = service.get_job(call.job_id)
    assert job["status"] == "paused" and job["voice_state"] == "cold"


def test_release_failure_does_not_start_new_task(resumed, monkeypatch):
    service, gateway, _, call, lease, runners = resumed
    call.detach(lease)
    original = runners[0].close

    def fail():
        raise RuntimeError("fixture release failed")

    monkeypatch.setattr(runners[0], "close", fail)
    try:
        waiting = service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": "fox"})
        assert waiting["status"] == "waiting"
        assert "fixture release failed" in waiting["waiting_reason"]
        assert gateway.sent == []
        assert not runners[0].closed
    finally:
        monkeypatch.setattr(runners[0], "close", original)


@pytest.mark.parametrize("invalid", [{"aspect": "invalid"}, {"seed": -1}, {"fast": "yes"}])
def test_invalid_basic_parameters_do_not_evict_hot_runtime(resumed, invalid):
    service, gateway, _, call, lease, runners = resumed
    call.detach(lease)
    with pytest.raises(ValueError):
        service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": "fox", **invalid})
    assert not gateway.sent
    assert not runners[0].closed and call.thread.is_alive()


def test_live_avatar_default_voice_mode_still_yields_paused_runtime(live):
    service, payload, entered, proceed = live
    manager = VoiceCalls(service, runner_factory=lambda _: Runner())
    service.voice_calls = manager
    call, lease = manager.connect({"type": "start", "id": str(uuid4()), "instruct": "女声"})
    until(call, "phase")
    call.detach(lease)
    try:
        job = service.submit({**payload, "voice_mode": None})
        assert entered.wait(2)
        assert job["workflow"] == "live_avatar" and not call.thread.is_alive()
    finally:
        proceed.set()


@pytest.mark.parametrize("instruct", ["", None])
def test_live_reference_with_optional_expression_yields_paused_runtime(live, instruct):
    service, payload, entered, proceed = live
    manager = VoiceCalls(service, runner_factory=lambda _: Runner())
    service.voice_calls = manager
    call, lease = manager.connect({"type": "start", "id": str(uuid4()), "instruct": "女声"})
    until(call, "phase")
    call.detach(lease)
    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        output.writeframes(b"\x20\x01" * 24000)
    reference = service.upload(audio.getvalue(), "voice.wav")
    try:
        job = service.submit(
            {
                **payload,
                "voice_mode": "reference",
                "instruct": instruct,
                "reference_id": reference["id"],
                "reference_text": "准确参考文字",
            }
        )
        assert entered.wait(2)
        assert job["voice_mode"] == "reference" and job["instruct"] == ""
        assert not call.thread.is_alive()
    finally:
        proceed.set()


def test_avatar_reference_default_remains_valid_during_hot_reclaim(chat):
    service, payload, _, _, _ = chat
    manager = VoiceCalls(service, runner_factory=lambda _: Runner())
    service.voice_calls = manager
    call, lease = manager.connect({"type": "start", "id": str(uuid4()), "instruct": "女声"})
    until(call, "phase")
    call.detach(lease)
    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        output.writeframes(b"\x20\x01" * 24000)
    reference = service.upload(audio.getvalue(), "voice.wav")
    job = service.avatar_chat.start(
        {
            **payload,
            "voice_mode": None,
            "instruct": None,
            "reference_id": reference["id"],
            "reference_text": "准确参考文字",
        }
    )
    ready = wait_for(service, job["id"], lambda value: value["chat_phase"] == "ready")
    assert ready["voice_mode"] == "reference" and not call.thread.is_alive()


def test_cold_resume_does_not_report_previous_ready_before_preparation(resumed):
    service, _, manager, call, _, _ = resumed
    call.end()
    call.wait()
    job = service.get_job(call.job_id)
    job["model_phase"] = "ready"
    service._save(job)
    entered, proceed = threading.Event(), threading.Event()
    runner = Runner()

    def prepare(*args):
        entered.set()
        assert proceed.wait(3)

    runner.prepare = prepare
    manager.factory = lambda _: runner
    try:
        new, lease = manager.connect({"type": "resume", "id": call.job_id})
        assert entered.wait(2)
        assert not new.ready
        phases = [event["phase"] for event in new.read_events(lease) if event["type"] == "phase"]
        assert phases == ["preparing"]
    finally:
        proceed.set()


@pytest.mark.parametrize("reason", ["deleted", "turn_limit", "reference_missing"])
def test_cold_resume_rejects_unrecoverable_history_without_starting_model(resumed, reason):
    service, _, manager, call, _, runners = resumed
    call.end()
    call.wait()
    job = service.get_job(call.job_id)
    if reason == "deleted":
        service._save(job, hidden=True)
    elif reason == "turn_limit":
        job["chat_turns"] = [{}] * 60
        service._save(job)
    else:
        job.update(voice_mode="reference", reference_id=str(uuid4()))
        service._save(job)
    with pytest.raises((ValueError, KeyError)):
        manager.connect({"type": "resume", "id": call.job_id})
    assert len(runners) == 1 and not manager.busy


def test_server_restart_recovers_history_without_replaying_old_requests(resumed):
    service, _, manager, call, _, runners = resumed
    manager.close()
    job = service.get_job(call.job_id)
    job.update(
        status="running",
        chat_turns=[{"id": str(uuid4()), "user": "旧问题", "reply": "", "status": "running"}],
        image_tasks=[{"id": str(uuid4()), "status": "generating"}],
    )
    service._save(job)
    restored = VoiceCalls(service, runner_factory=lambda _: Runner())
    service.voice_calls = restored
    try:
        recovered = service.get_job(call.job_id)
        assert recovered["voice_state"] == "cold"
        assert recovered["chat_turns"][0]["status"] == "interrupted"
        assert recovered["image_tasks"][0]["status"] == "cancelled"
        new, _ = restored.connect({"type": "resume", "id": call.job_id})
        until(new, "phase")
        assert new.runner.histories == []
        assert len(service.list_jobs()) == 1 and len(runners) == 1
    finally:
        restored.close()


@pytest.mark.parametrize("action", ["resume", "redo"])
@pytest.mark.parametrize("segment_count", [3, 5])
def test_long_video_history_reclaim_uses_per_segment_text_limit(long_video, action, segment_count):
    _, gateway, service, payload = long_video
    job = service.submit(
        {**payload, "segments": [{"prompt": "景" * 2000, "seconds": 5}] * segment_count}
    )
    gateway.queue = {"queue_running": [], "queue_pending": []}
    job["status"] = "failed"
    job["segments"][0]["status"] = "failed"
    service._save(job)
    manager = VoiceCalls(service, runner_factory=lambda _: Runner())
    service.voice_calls = manager
    call, lease = manager.connect({"type": "start", "id": str(uuid4()), "instruct": "女声"})
    until(call, "phase")
    call.detach(lease)
    result = service.long_video.action(job["id"], action, index=0 if action == "redo" else None)
    assert result["status"] == "queued" and not call.thread.is_alive()
    assert len(result["segments"]) == segment_count


def test_brief_resume_between_ticks_restarts_cache_deadline(resumed):
    service, _, manager, call, lease, runners = resumed
    clock = [1000.0]
    service.config.monotonic = lambda: clock[0]
    call.detach(lease)
    service.gpu.tick()
    clock[0] = 1290
    again, fresh = manager.connect({"type": "resume", "id": call.job_id})
    assert again is call
    call.detach(fresh)
    service.gpu.tick()
    clock[0] = 1300
    service.gpu.tick()
    assert not runners[0].closed
