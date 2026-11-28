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
            self.prepared_job = job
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


def test_eight_completed_avatar_turns_keep_first_question(chat, monkeypatch):
    monkeypatch.setattr("minimax.chat_history.llm_values", lambda _: {})
    service, _, runner, _, release = chat
    job = start(chat)
    release.set()
    for index in range(8):
        service.avatar_chat.send(job["id"], {"id": str(uuid4()), "text": f"问题{index}"})
        job = wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")
    assert len(runner.histories[-1]) == 15
    assert runner.histories[-1][0]["content"] == "问题0"
    assert job["llm_context_start"] == 0


def test_usage_survives_cancelled_avatar_output(chat):
    service, _, runner, entered, release = chat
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
    job = start(chat)
    turn_id = str(uuid4())
    service.avatar_chat.send(job["id"], {"id": turn_id, "text": "你好"})
    assert entered.wait(1)
    service.avatar_chat.interrupt(job["id"], turn_id)
    release.set()
    job = wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")
    assert job["chat_turns"][0]["status"] == "interrupted"
    assert len(job["chat_turns"][0]["llm_usage"]) == 1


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
    service, payload, runner, *_ = chat
    start(chat)
    waiting = service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": "fox"})
    assert waiting["status"] == "waiting"
    assert runner.closed == 0
    with pytest.raises(ValueError):
        service.submit(
            {
                "id": str(uuid4()),
                "workflow": "live_avatar",
                "target_id": payload["target_id"],
                "prompt": "hi",
                "instruct": "voice",
            }
        )
    assert service.get_job(waiting["id"])["status"] == "waiting"
    assert runner.closed == 0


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


def test_reference_voice_and_persona_are_persisted_and_protected(chat, monkeypatch):
    import io
    import wave

    service, payload, runner, _, release = chat
    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        output.writeframes(b"\x20\x01" * 24000)
    reference = service.upload(audio.getvalue(), "voice.wav")
    body = {
        **payload,
        "voice_mode": "reference",
        "reference_id": reference["id"],
        "reference_text": "这是准确的参考文字。",
        "instruct": "",
        "persona": "你叫林夏，是我的朋友。",
    }
    job = service.avatar_chat.start(body)
    job = wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")
    assert job["persona"] == body["persona"] and job["voice_mode"] == "reference"
    assert {f["id"] for f in job["inputs"]} == {body["target_id"], reference["id"]}
    assert runner.prepared_job["reference_text"] == body["reference_text"]
    assert runner.prepared_job["_reference_path"] == str(service.file_path(reference["id"]))
    assert not service.delete_assets([reference["id"]])["results"][0]["deleted"]
    assert "_reference_path" not in service.get_job(job["id"])
    assert (
        service.avatar_chat.start({**body, "persona": "另一种身份"})["persona"] == body["persona"]
    )
    release.set()


@pytest.mark.parametrize(
    "change",
    [
        {"persona": " "},
        {"persona": "字" * 4001},
        {"voice_mode": "unknown"},
        {"voice_mode": "reference", "reference_id": None},
    ],
)
def test_invalid_persona_or_voice_source_rejected_before_prepare(chat, change):
    service, payload, runner, *_ = chat
    with pytest.raises((ValueError, KeyError)):
        service.avatar_chat.start({**payload, **change})
    assert runner.prepared == 0


@pytest.mark.parametrize("kind", ["image", "deleted", "long", "missing"])
def test_unusable_reference_rejected_before_allocating_models(chat, kind):
    import io
    import wave

    service, payload, runner, *_ = chat
    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        output.writeframes(b"\x20\x01" * 24000)
    reference = service.upload(audio.getvalue(), "voice.wav")
    if kind == "image":
        reference = service._file(payload["target_id"])
    elif kind == "deleted":
        service.delete_assets([reference["id"]])
    elif kind == "long":
        service.db.execute("UPDATE files SET duration=31 WHERE id=?", (reference["id"],))
        service.db.commit()
    else:
        service.file_path(reference["id"]).unlink()
    with pytest.raises((ValueError, KeyError)):
        service.avatar_chat.start(
            {
                **payload,
                "voice_mode": "reference",
                "reference_id": reference["id"],
                "reference_text": "你好",
            }
        )
    assert runner.prepared == 0


def test_reference_transcription_is_outside_database_lock_and_saved(chat, monkeypatch):
    import io
    import wave

    service, payload, runner, *_ = chat
    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        output.writeframes(b"\x20\x01" * 24000)
    reference = service.upload(audio.getvalue(), "voice.wav")
    lock_free = threading.Event()

    def transcribe(file_id):
        def read_other_request():
            with service.lock:
                lock_free.set()

        other = threading.Thread(target=read_other_request)
        other.start()
        assert lock_free.wait(1)
        other.join(1)
        assert file_id == reference["id"]
        return {"text": "准确文字。"}

    monkeypatch.setattr(service, "transcript", transcribe)
    job = service.avatar_chat.start(
        {
            **payload,
            "voice_mode": "reference",
            "reference_id": reference["id"],
            "reference_text": "",
        }
    )
    saved = wait_for(service, job["id"], lambda j: j["chat_phase"] == "ready")
    assert saved["reference_text"] == runner.prepared_job["reference_text"] == "准确文字。"
