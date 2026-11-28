import threading
from uuid import uuid4

import pytest

from minimax.mobile_service import MobileService
from tests.test_audio_reference_http import recording
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup


@pytest.fixture
def live(setup, monkeypatch):
    config, comfy, service = setup
    entered, proceed = threading.Event(), threading.Event()

    class Runner:
        def require_ready(self):
            pass

        def run(self, job, image, folder, emit, check):
            self.received = job
            entered.set()
            assert proceed.wait(3)
            check()
            emit(
                {"event": "sentence", "text": job["prompt"], "seconds": 5.76, "compute_seconds": 1}
            )
            for index in range(2):
                check()
                path = folder / f"chunk-{index:04}.mp4"
                path.write_bytes(b"video")
                emit(
                    {
                        "event": "chunk",
                        "index": index,
                        "path": str(path),
                        "seconds": 2.88,
                        "frames": 72,
                        "compute_seconds": 1,
                        "export_seconds": 0.1,
                    }
                )

        def assemble(self, paths, output, check):
            check()
            assert len(paths) == 2
            output.write_bytes(b"final")

        def close(self):
            proceed.set()

    service.live_avatar._runner = Runner()
    monkeypatch.setattr(
        "minimax.live_avatar.MediaProbe.video",
        lambda path, **kw: (512, 512, 5.76 if "final" in path.name else 2.88),
    )
    picture = service.upload(image_bytes((512, 512)), "face.png")
    payload = {
        "id": str(uuid4()),
        "workflow": "live_avatar",
        "target_id": picture["id"],
        "prompt": "这是测试台词。我们要验证持续口播的完整作业流程。",
        "instruct": "温柔清晰的成年女性",
        "live_source": "text",
    }
    yield service, payload, entered, proceed
    proceed.set()
    service.close()


def test_main_entry_persists_chunks_and_final_once(live, setup):
    service, payload, entered, proceed = live
    job = service.submit(payload)
    assert entered.wait(2)
    assert service.submit(payload)["id"] == job["id"]
    service.refresh()
    assert service.get_job(job["id"])["status"] == "running"
    with pytest.raises(ValueError):
        service.submit({**payload, "id": str(uuid4())})
    waiting = service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": "fox"})
    assert waiting["status"] == "waiting"
    service.task_queue.cancel(waiting["id"])
    assert not service.delete_assets([payload["target_id"]])["results"][0]["deleted"]
    proceed.set()
    service.live_avatar.wait()
    result = service.get_job(job["id"])
    assert result["audio_model"] == "breeze2"
    assert result["live_video_model"] == "soulx_lite"
    assert result["status"] == "completed" and result["seconds"] == 5.76
    assert len(result["live_chunks"]) == 2 and len(result["outputs"]) == 3
    assert result["final_id"] in {f["id"] for f in result["outputs"]}
    config, comfy, _ = setup
    restored = MobileService(config, comfy)
    assert restored.get_job(job["id"])["final_id"] == result["final_id"]
    restored.close()
    assert service.delete_jobs([job["id"]])["results"][0]["deleted"]
    assert service.file_path(payload["target_id"]).exists()


def test_stop_and_delete_while_running_do_not_continue_or_leak_inputs(live):
    service, payload, entered, proceed = live
    job = service.submit(payload)
    assert entered.wait(2)
    assert service.live_avatar.stop(job["id"])["stop_requested"]
    assert service.delete_jobs([job["id"]])["results"][0]["pending"]
    proceed.set()
    service.live_avatar.wait()
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"
    assert service.file_path(payload["target_id"]).exists()


@pytest.mark.parametrize(
    "change",
    [
        {"prompt": ""},
        {"prompt": "甲" * 8001},
        {"instruct": ""},
        {"live_source": "bad"},
        {"audio_model": "ming3"},
        {"target_id": None},
    ],
)
def test_invalid_submission_is_rejected_before_recording(live, change):
    service, payload, entered, _ = live
    with pytest.raises((ValueError, KeyError)):
        service.submit({**payload, **change})
    assert not entered.is_set() and not service.list_jobs()


def test_restart_does_not_replay_native_inference(live, setup):
    service, payload, entered, proceed = live
    job = service.submit(payload)
    assert entered.wait(2)
    config, comfy, _ = setup
    restored = MobileService(config, comfy)
    assert restored.get_job(job["id"])["status"] == "failed"
    restored.close()
    proceed.set()
    service.live_avatar.wait()


def test_failure_keeps_completed_chunks(live):
    service, payload, _, proceed = live
    original = service.live_avatar.runner.run

    def fail(job, image, folder, emit, check):
        original(job, image, folder, emit, check)
        raise RuntimeError("upstream disconnected")

    service.live_avatar.runner.run = fail
    job = service.submit(payload)
    proceed.set()
    service.live_avatar.wait()
    result = service.get_job(job["id"])
    assert result["status"] == "failed" and len(result["live_chunks"]) == 2
    assert len(result["outputs"]) == 2


def test_reference_voice_is_persisted_protected_and_passed_to_runner(live):
    service, payload, entered, proceed = live
    reference = service.upload(recording(), "voice.wav")
    body = {
        **payload,
        "voice_mode": "reference",
        "reference_id": reference["id"],
        "reference_text": "  这是准确参考文字。  ",
        "instruct": "",
    }
    job = service.submit(body)
    assert entered.wait(2)
    assert job["voice_mode"] == "reference" and job["instruct"] == ""
    assert job["reference_text"] == "这是准确参考文字。"
    assert {f["id"] for f in job["inputs"]} == {payload["target_id"], reference["id"]}
    assert service.live_avatar.runner.received["_reference_path"] == str(
        service.file_path(reference["id"])
    )
    assert "_reference_path" not in service.get_job(job["id"])
    assert not service.delete_assets([reference["id"]])["results"][0]["deleted"]
    assert service.submit(body)["id"] == job["id"]
    proceed.set()
    service.live_avatar.wait()
    assert service.get_job(job["id"])["status"] == "completed"


@pytest.mark.parametrize(
    "change",
    [
        {"voice_mode": "invalid"},
        {"reference_id": None},
        {"reference_text": ""},
        {"reference_text": None},
        {"reference_text": "字" * 1001},
        {"instruct": "字" * 1001},
    ],
)
def test_invalid_reference_contract_is_rejected(live, change):
    service, payload, entered, _ = live
    reference = service.upload(recording(), "voice.wav")
    body = {
        **payload,
        "voice_mode": "reference",
        "reference_id": reference["id"],
        "reference_text": "参考文字",
        "instruct": "",
    }
    with pytest.raises((ValueError, KeyError)):
        service.submit({**body, **change})
    assert not entered.is_set() and not service.list_jobs()


@pytest.mark.parametrize(
    "kind", ["image", "deleted", "missing", "long", "short", "unknown-duration"]
)
def test_unusable_voice_reference_is_rejected(live, kind):
    service, payload, entered, _ = live
    reference = service.upload(recording(), "voice.wav")
    if kind == "image":
        reference = service._file(payload["target_id"])
    elif kind == "deleted":
        service.delete_assets([reference["id"]])
    elif kind == "missing":
        service.file_path(reference["id"]).unlink()
    else:
        duration = {"long": 31, "short": 0.2, "unknown-duration": None}[kind]
        service.db.execute("UPDATE files SET duration=? WHERE id=?", (duration, reference["id"]))
        service.db.commit()
    with pytest.raises((ValueError, KeyError)):
        service.submit(
            {
                **payload,
                "voice_mode": "reference",
                "reference_id": reference["id"],
                "reference_text": "参考文字",
                "instruct": "",
            }
        )
    assert not entered.is_set() and not service.list_jobs()
