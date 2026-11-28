import base64
import threading
import time
from uuid import uuid4

import pytest

from minimax.voice_calls import VoiceCalls
from tests.test_mobile_service import setup as setup
from tests.test_voice_activity import pcm


class Runner:
    def __init__(self):
        self.histories = []
        self.closed = False
        self.release = threading.Event()
        self.entered = threading.Event()
        self.block = False

    def require_ready(self):
        pass

    def text_source(self):
        return type("Source", (), {"available": True})()

    def prepare(self, job, folder, emit, check):
        check()

    def transcribe(self, data, check):
        check()
        return "你好"

    def answer(self, messages, emit, check, alive):
        self.histories.append(messages)
        self.entered.set()
        if self.block:
            assert self.release.wait(2)
        check()
        emit({"event": "text", "text": "你好呀。"})
        emit(
            {
                "event": "audio",
                "pcm": base64.b64encode(pcm(0.3, 100)).decode(),
                "sample_rate": 24000,
                "sequence": 0,
            }
        )

    def close(self):
        self.closed = True
        self.release.set()


def until(call, kind):
    deadline = time.monotonic() + 3
    values = []
    while time.monotonic() < deadline:
        event = call.events.get(timeout=3)
        values.append(event)
        if event["type"] == kind:
            return event, values
    raise AssertionError(values)


@pytest.fixture
def call(setup):
    _, _, service = setup
    runner = Runner()
    manager = VoiceCalls(service, runner_factory=lambda _: runner)
    service.voice_calls = manager
    call = manager.start({"id": str(uuid4()), "persona": "朋友", "instruct": "自然女声"})
    until(call, "phase")
    yield call, runner, service
    manager.close()
    service.close()


def speak(call, seconds=0.4):
    data = pcm(seconds, 2000) + pcm(0.7)
    for start in range(0, len(data), 1280):
        call.feed(data[start : start + 1280])


def test_real_controller_entry_streams_registers_audio_and_gates_gpu(call):
    connection, runner, service = call
    speak(connection)
    event, events = until(connection, "turn_end")
    assert event["status"] == "completed"
    assert [
        e["type"] for e in events if e["type"] in {"speech_start", "transcript", "text", "audio"}
    ] == ["speech_start", "transcript", "text", "audio"]
    job = service.get_job(connection.job_id)
    assert job["workflow"] == "voice_chat" and len(job["outputs"]) == 1
    assert job["outputs"][0]["media_type"] == "audio/wav"
    assert runner.histories == [[{"role": "user", "content": "你好"}]]
    waiting = service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": "fox"})
    assert waiting["status"] == "waiting"
    service.refresh()
    assert service.get_job(waiting["id"])["status"] == "waiting"
    assert service.get_job(connection.job_id)["status"] == "running"
    assert not runner.closed


def test_eight_turns_retain_early_input_and_persist_usage(call, monkeypatch):
    monkeypatch.setattr("minimax.chat_history.llm_values", lambda _: {})
    connection, runner, service = call
    original = runner.answer

    def answer(messages, emit, check, alive):
        emit(
            {
                "event": "llm_usage",
                "usage": {
                    "prompt_tokens": 100,
                    "prompt_cache_hit_tokens": 80,
                    "prompt_cache_miss_tokens": 20,
                },
            }
        )
        original(messages, emit, check, alive)

    runner.answer = answer
    for _ in range(8):
        speak(connection)
        event, _ = until(connection, "turn_end")
        connection.control({"type": "played", "turn_id": event["turn_id"], "samples": 4800})
    assert len(runner.histories[-1]) == 15
    assert runner.histories[-1][0] == {"role": "user", "content": "你好"}
    job = service.get_job(connection.job_id)
    assert job["llm_context_start"] == 0
    assert len(job["chat_turns"]) == 8
    assert job["chat_turns"][-1]["llm_usage"][0]["prompt_cache_hit_tokens"] == 80


def test_usage_survives_cancelled_voice_output(call):
    connection, runner, service = call
    original = runner.answer

    def answer(messages, emit, check, alive):
        try:
            original(messages, emit, check, alive)
        finally:
            emit(
                {
                    "event": "llm_usage",
                    "usage": {
                        "prompt_tokens": None,
                        "prompt_cache_hit_tokens": None,
                        "prompt_cache_miss_tokens": None,
                    },
                }
            )

    runner.answer = answer
    runner.block = True
    speak(connection)
    assert runner.entered.wait(1)
    with connection.lock:
        connection.answer_epoch += 1
    runner.release.set()
    event, _ = until(connection, "turn_end")
    assert event["status"] == "interrupted"
    assert len(service.get_job(connection.job_id)["chat_turns"][0]["llm_usage"]) == 1


def test_delivery_is_streamed_and_persisted_separately_from_dialogue(call):
    connection, runner, service = call
    answer = runner.answer

    def expressive(messages, emit, check, alive):
        emit({"event": "delivery", "instruction": "轻松，愉快。"})
        answer(messages, emit, check, alive)

    runner.answer = expressive
    speak(connection)
    event, events = until(connection, "turn_end")
    assert event["status"] == "completed"
    delivery = next(e for e in events if e["type"] == "delivery")
    assert delivery == {
        "type": "delivery",
        "turn_id": event["turn_id"],
        "instruction": "轻松，愉快。",
    }
    turn = service.get_job(connection.job_id)["chat_turns"][0]
    assert turn["voice_instruction"] == "轻松，愉快。"
    assert turn["reply"] == "你好呀。"


@pytest.mark.parametrize("instruction", [None, 1, "", "字" * 121])
def test_invalid_delivery_fails_turn_before_audio(call, instruction):
    connection, runner, service = call
    runner.answer = lambda messages, emit, check, alive: emit(
        {"event": "delivery", "instruction": instruction}
    )
    speak(connection)
    event, events = until(connection, "turn_end")
    assert event["status"] == "failed"
    assert not any(e["type"] == "audio" for e in events)
    assert not service.get_job(connection.job_id)["outputs"]


def test_user_context_survives_barge_in_but_unheard_answers_do_not(call):
    connection, runner, _ = call
    speak(connection)
    first, _ = until(connection, "turn_end")
    speak(connection, 1.2)
    second, _ = until(connection, "turn_end")
    assert len(runner.histories[-1]) == 2
    assert all(message["role"] == "user" for message in runner.histories[-1])
    connection.control({"type": "played", "turn_id": second["turn_id"], "samples": 4800})
    speak(connection)
    until(connection, "turn_end")
    assert len(runner.histories[-1]) == 4
    assert runner.histories[-1][2] == {"role": "assistant", "content": "你好呀。"}
    assert first["turn_id"] != second["turn_id"]


def test_barge_in_discards_late_audio_and_next_turn_runs(call):
    connection, runner, service = call
    runner.block = True
    speak(connection)
    assert runner.entered.wait(1)
    old = service.get_job(connection.job_id)["chat_turns"][-1]["id"]
    speak(connection, 1.2)
    runner.release.set()
    runner.block = False
    _, events = until(connection, "turn_end")
    if events[-1]["turn_id"] == old:
        _, more = until(connection, "turn_end")
        events += more
    assert not [e for e in events if e["type"] == "audio" and e["turn_id"] == old]
    assert service.get_job(connection.job_id)["chat_turns"][0]["status"] == "interrupted"
    assert not runner.closed


def test_mute_and_end_release_and_ignore_pending_input(call):
    connection, runner, service = call
    connection.control({"type": "mute", "muted": True})
    speak(connection)
    assert not runner.entered.wait(0.05)
    connection.end()
    connection.wait()
    assert runner.closed
    assert service.get_job(connection.job_id)["status"] == "completed"
    with pytest.raises(InterruptedError):
        connection.feed(pcm(0.1))


def test_duplicate_id_rejected_without_starting_second_call(call):
    connection, _, service = call
    with pytest.raises(ValueError):
        service.voice_calls.start({"id": connection.job_id, "persona": "x", "instruct": "x"})


def test_native_worker_failure_ends_session_instead_of_showing_ready(call):
    connection, runner, service = call
    runner.workers = [type("Worker", (), {"closed": True})()]
    speak(connection)
    connection.thread.join(2)
    assert not connection.thread.is_alive()
    assert service.get_job(connection.job_id)["status"] == "failed"


def test_hangup_during_answer_is_normal_completion_even_after_workers_close(call):
    connection, runner, service = call
    worker = type("Worker", (), {"closed": False})()
    runner.workers = [worker]
    runner.block = True
    speak(connection)
    assert runner.entered.wait(1)
    connection.end()
    worker.closed = True
    runner.close()
    connection.wait()
    assert service.get_job(connection.job_id)["status"] == "completed"
    assert service.get_job(connection.job_id)["chat_turns"][0]["status"] == "interrupted"


@pytest.mark.parametrize("mode", [[], {}, 1])
def test_invalid_voice_mode_has_no_side_effects(setup, mode):
    _, _, service = setup
    service.voice_calls.factory = lambda _: Runner()
    with pytest.raises(ValueError):
        service.voice_calls.start({"id": str(uuid4()), "voice_mode": mode, "instruct": "voice"})
    assert not service.active_jobs()
    service.close()


def test_playing_audio_is_not_interrupted_by_low_energy_or_brief_sound(call):
    connection, _, service = call
    speak(connection)
    first, _ = until(connection, "turn_end")
    data = pcm(2, 600) + pcm(0.2, 2500) + pcm(0.7)
    for start in range(0, len(data), 1280):
        connection.feed(data[start : start + 1280])
    assert connection.latest == first["turn_id"]
    job = service.get_job(connection.job_id)
    assert len(job["chat_turns"]) == 1
    assert job["chat_turns"][0]["status"] == "completed"
    speak(connection, 1.2)
    second, _ = until(connection, "turn_end")
    assert second["turn_id"] != first["turn_id"]
    assert service.get_job(connection.job_id)["chat_turns"][0]["status"] == "interrupted"


def test_thinking_answer_has_the_same_one_second_interrupt_guard(call):
    connection, runner, service = call
    runner.block = True
    speak(connection)
    assert runner.entered.wait(1)
    first = connection.latest
    speak(connection, 0.4)
    assert connection.latest == first
    assert service.get_job(connection.job_id)["chat_turns"][0]["status"] == "running"
    speak(connection, 1.2)
    assert connection.latest != first
    runner.release.set()


def test_fully_heard_answer_allows_short_question_before_worker_loop_resumes(call, monkeypatch):
    connection, _, _ = call
    finished = threading.Event()
    release = threading.Event()
    original = connection._answer

    def delayed(*args):
        original(*args)
        finished.set()
        assert release.wait(3)

    monkeypatch.setattr(connection, "_answer", delayed)
    try:
        speak(connection)
        turn, _ = until(connection, "turn_end")
        assert finished.wait(1)
        connection.control({"type": "played", "turn_id": turn["turn_id"], "samples": 4800})
        previous = connection.latest
        speak(connection)
        assert connection.latest != previous
    finally:
        release.set()


def test_audio_gap_discards_partial_utterance_without_ending_call(call):
    connection, runner, _ = call
    connection.feed(pcm(0.3, 2000))
    connection.control({"type": "audio_gap"})
    connection.feed(pcm(0.7))
    assert connection.pending is None
    assert not runner.histories
    assert not connection.stop.is_set()
    speak(connection)
    assert until(connection, "turn_end")[0]["status"] == "completed"


def test_audio_gap_notice_is_queued_after_earlier_speech_events(call):
    connection, _, _ = call
    connection.feed(pcm(0.3, 2000))
    connection.control({"type": "audio_gap"})
    events = []
    while not connection.events.empty():
        events.append(connection.events.get_nowait())
    kinds = [event["type"] for event in events]
    assert "speech_start" in kinds
    assert "input_gap" in kinds
    assert kinds.index("speech_start") < kinds.index("input_gap")


def test_slow_asr_keeps_all_three_inputs_in_order(call):
    connection, runner, service = call
    entered, release = threading.Event(), threading.Event()
    seen = []

    def slow(data, check):
        number = len(seen) + 1
        seen.append(number)
        if number == 1:
            entered.set()
            assert release.wait(3)
        check()
        return f"第{number}句话"

    runner.transcribe = slow
    try:
        speak(connection)
        assert entered.wait(2)
        speak(connection, 1.2)
        speak(connection, 1.2)
        release.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            users = [t["user"] for t in service.get_job(connection.job_id)["chat_turns"]]
            if len(users) == 3:
                break
            time.sleep(0.01)
        assert users == ["第1句话", "第2句话", "第3句话"]
    finally:
        release.set()


def test_reconnect_focuses_pending_voice_but_does_not_requeue_text(call):
    connection, runner, service = call
    stream = str(uuid4())
    lease = connection.attach()
    connection.configure_audio(stream, lease=lease)
    connection._begin()
    voice = connection.input_turn
    # 隔离识别完成到回答开始的窗口，直接保存可恢复的输入记录。
    with connection.lock, service.lock:
        job = connection._job()
        job["chat_turns"].append(
            {
                "id": voice,
                "user": "已识别语音",
                "reply": "",
                "status": "waiting",
                "chunks": [],
                "generated_samples": 0,
            }
        )
        service._save(job)
        connection.detach(lease)
        fresh = connection.attach()
        connection.configure_audio(stream, lease=fresh)
        assert connection.pending and connection.pending[0] == voice
        events = connection.read_events(fresh)
        assert any(e.get("turn_id") == voice and e["type"] == "input_focus" for e in events)
        connection.pending = None
        connection._begin(str(uuid4()))
        text = connection.input_turn
        job = connection._job()
        job["chat_turns"].append(
            {
                "id": text,
                "user": "文字问题",
                "reply": "",
                "status": "waiting",
                "chunks": [],
                "generated_samples": 0,
            }
        )
        service._save(job)
        connection.detach(fresh)
        final = connection.attach()
        connection.configure_audio(stream, lease=final)
        assert connection.pending is None


def test_catchup_audio_uses_capture_time_interrupt_state(call):
    connection, runner, service = call
    runner.block = True
    speak(connection)
    assert runner.entered.wait(1)
    first = connection.latest
    lease = connection.attach()
    stream = str(uuid4())
    connection.configure_audio(stream, lease=lease)
    try:
        # 这段短话录于模型尚未回答时；补传时模型正在处理旧回答。
        data = pcm(0.4, 2000) + pcm(0.7)
        for seq, offset in enumerate(range(0, len(data), 2560)):
            connection.accept_audio(stream, seq, data[offset : offset + 2560], 0, lease=lease)
        assert connection.latest != first
        deadline = time.monotonic() + 2
        while (
            time.monotonic() < deadline
            and len(service.get_job(connection.job_id)["chat_turns"]) < 2
        ):
            time.sleep(0.01)
        assert len(service.get_job(connection.job_id)["chat_turns"]) == 2
    finally:
        runner.release.set()
