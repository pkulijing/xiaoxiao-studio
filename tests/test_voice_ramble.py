import time
from uuid import uuid4

import pytest

from minimax.voice_calls import VoiceCalls
from tests.test_mobile_service import setup as setup
from tests.test_voice_calls import Runner, until


class RambleRunner(Runner):
    def require_ready(self, *, ramble=False):
        self.ramble = ramble


@pytest.fixture
def ramble(setup):
    _, _, service = setup
    runner = RambleRunner()
    manager = VoiceCalls(service, runner_factory=lambda _: runner)
    service.voice_calls = manager
    call, lease = manager.connect(
        {
            "type": "start",
            "id": str(uuid4()),
            "persona": "朋友",
            "instruct": "自然女声",
            "conversation_mode": "ramble",
            "topic": "下雨天不想上班",
        }
    )
    while not call.ready:
        until(call, "phase")
    yield call, runner, service, lease
    manager.close()
    service.close()


def ready(call, lease):
    call.control({"type": "ramble_ready"}, lease=lease)


def played(call, turn_id, *, lease=None):
    call.control({"type": "played", "turn_id": turn_id, "samples": 4800}, lease=lease)


def test_ramble_starts_without_input_then_waits_for_full_playback(ramble):
    call, runner, service, lease = ramble
    assert not runner.histories
    ready(call, lease)
    event, _ = until(call, "turn_end")
    job = service.get_job(call.job_id)
    assert runner.ramble
    assert job["topic"] == "下雨天不想上班"
    assert job["chat_turns"][0]["automatic"] and not job["chat_turns"][0]["user"]
    assert "下雨天不想上班" in runner.histories[0][-1]["content"]
    call.wake.set()
    time.sleep(0.15)
    assert len(runner.histories) == 1
    played(call, event["turn_id"])
    played(call, event["turn_id"])
    event2, _ = until(call, "turn_end")
    assert event2["turn_id"] != event["turn_id"]
    assert len(runner.histories) == 2
    assert {"role": "assistant", "content": "你好呀。"} in runner.histories[1]


def test_pause_cancels_inflight_then_continue_ignores_late_played(ramble):
    call, runner, service, lease = ramble
    runner.block = True
    ready(call, lease)
    assert runner.entered.wait(2)
    call.control({"type": "ramble_pause"}, lease=lease)
    runner.release.set()
    event, _ = until(call, "turn_end")
    assert event["status"] == "interrupted"
    assert service.get_job(call.job_id)["ramble_paused"]
    call.control({"type": "ramble_continue"}, lease=lease)
    event2, _ = until(call, "turn_end")
    assert event2["turn_id"] != event["turn_id"]
    assert len(runner.histories) == 2


def test_disconnect_stops_and_manual_pause_survives_reattach(ramble):
    call, runner, _, lease = ramble
    ready(call, lease)
    until(call, "turn_end")
    call.control({"type": "ramble_pause"}, lease=lease)
    call.detach(lease)
    lease = call.attach()
    ready(call, lease)
    time.sleep(0.15)
    assert len(runner.histories) == 1
    call.control({"type": "ramble_continue"}, lease=lease)
    until(call, "turn_end")
    assert len(runner.histories) == 2


def test_generation_failure_pauses_instead_of_retrying(ramble):
    call, runner, service, lease = ramble

    def fail(*args):
        raise ValueError("模型暂时不可用")

    runner.answer = fail
    ready(call, lease)
    event, _ = until(call, "turn_end")
    assert event["status"] == "failed"
    assert service.get_job(call.job_id)["ramble_paused"]
    time.sleep(0.15)
    assert len(service.get_job(call.job_id)["chat_turns"]) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"topic": ""},
        {"topic": "x" * 501},
        {"topic": 1},
        {"conversation_mode": "unknown"},
        {"conversation_mode": []},
        {"image_agent": True},
    ],
)
def test_invalid_mode_or_topic_is_rejected(setup, changes):
    _, _, service = setup
    service.voice_calls.factory = lambda _: RambleRunner()
    with pytest.raises(ValueError):
        service.voice_calls.start(
            {
                "id": str(uuid4()),
                "instruct": "自然女声",
                "conversation_mode": "ramble",
                "topic": "下雨天",
                **changes,
            }
        )


def test_ramble_rejects_user_input_and_releases_at_segment_limit(ramble):
    call, _, _, lease = ramble
    with pytest.raises(ValueError):
        call.control({"type": "text", "id": str(uuid4()), "text": "你好"}, lease=lease)
    with pytest.raises(ValueError):
        call.feed(bytes(640))
    call.MAX_TURNS = 1
    ready(call, lease)
    event, _ = until(call, "turn_end")
    played(call, event["turn_id"])
    call.thread.join(3)
    assert not call.thread.is_alive()


def test_partial_playback_and_detach_do_not_schedule_next_segment(ramble):
    call, runner, _, lease = ramble
    ready(call, lease)
    event, _ = until(call, "turn_end")
    call.control({"type": "played", "turn_id": event["turn_id"], "samples": 2400}, lease=lease)
    call.detach(lease)
    time.sleep(0.15)
    assert len(runner.histories) == 1
    with pytest.raises(InterruptedError):
        played(call, event["turn_id"], lease=lease)
    lease = call.attach()
    ready(call, lease)
    until(call, "turn_end")
    assert len(runner.histories) == 2


def test_playback_ack_before_generation_finishes_still_continues(ramble):
    call, runner, _, lease = ramble
    answer = runner.answer

    def early_ack(messages, emit, check, alive):
        answer(messages, emit, check, alive)
        played(call, call.latest, lease=lease)

    runner.answer = early_ack
    call.MAX_TURNS = 2
    ready(call, lease)
    until(call, "turn_end")
    until(call, "turn_end")
    call.thread.join(3)
    assert not call.thread.is_alive() and len(runner.histories) == 2


def test_explicit_continue_recovers_after_generation_failure(ramble):
    call, runner, _, lease = ramble
    original = runner.answer

    def fail(*args):
        raise ValueError("暂时失败")

    runner.answer = fail
    ready(call, lease)
    event, _ = until(call, "turn_end")
    assert event["status"] == "failed"
    runner.answer = original
    call.control({"type": "ramble_continue"}, lease=lease)
    event, _ = until(call, "turn_end")
    assert event["status"] == "completed"


def test_connection_deadline_still_applies_without_microphone(ramble):
    call, runner, service, _ = ramble
    service.config.monotonic = lambda: 2800
    call.wake.set()
    call.thread.join(3)
    assert not call.thread.is_alive() and not runner.histories


def test_disconnect_before_answer_claims_waiting_turn_can_resume(ramble, monkeypatch):
    import threading

    call, _, _, lease = ramble
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    answer = call._answer

    def gated(*args):
        entered.set()
        assert release.wait(3)
        try:
            answer(*args)
        finally:
            finished.set()

    monkeypatch.setattr(call, "_answer", gated)
    ready(call, lease)
    assert entered.wait(2)
    call.detach(lease)
    release.set()
    assert finished.wait(2)
    monkeypatch.setattr(call, "_answer", answer)
    lease = call.attach()
    ready(call, lease)
    event, _ = until(call, "turn_end")
    assert event["status"] == "completed"


def test_pause_control_ack_echoes_request_generation(ramble):
    call, _, _, lease = ramble
    ready(call, lease)
    until(call, "turn_end")
    call.control({"type": "ramble_pause", "control_id": 3}, lease=lease)
    event, _ = until(call, "ramble_state")
    assert event == {"type": "ramble_state", "paused": True, "control_id": 3}
