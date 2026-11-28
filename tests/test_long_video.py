import copy
import json
import subprocess
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup


@pytest.fixture
def long_video(setup, monkeypatch):
    config, fake, service = setup
    monkeypatch.setattr(service.lip_sync, "require_model", lambda model: None)
    picture = service.upload(image_bytes((512, 512)), "portrait.png")
    payload = {
        "id": str(uuid4()),
        "workflow": "long_video",
        "target_id": picture["id"],
        "seed": 42,
        "continuity": "tail",
        "segments": [
            {"prompt": "The woman turns slightly to her right.", "seconds": 5},
            {"prompt": "The woman looks back at the camera.", "seconds": 5},
        ],
    }
    yield config, fake, service, payload
    service.close()


def test_long_video_persists_first_stage_and_deduplicates(long_video):
    config, fake, service, payload = long_video
    job = service.submit(payload)
    assert job["workflow"] == "long_video"
    assert job["seconds"] == 10 and len(job["segments"]) == 2
    assert job["status"] == "queued"
    assert len(fake.sent) == 1
    assert fake.sent[0]["prompt_id"] == job["segments"][0]["backend_id"]
    assert fake.sent[0]["prompt"]["tail"]["inputs"]["batch_index"] == 119
    assert len(service.submit(payload)["inputs"]) == 1
    assert len(fake.sent) == 1
    restored = MobileService(config, fake)
    restored.refresh()
    assert restored.get_job(job["id"])["status"] == "queued"
    assert len(fake.sent) == 1
    restored.close()


def test_ten_second_segment_preserves_shared_i2v_contract(long_video):
    _, fake, service, payload = long_video
    payload["segments"] = [{"prompt": "The woman turns slowly.", "seconds": 10}]
    job = service.submit(payload)
    assert job["status"] == "queued"
    graph = fake.sent[-1]["prompt"]
    assert graph["104"]["inputs"]["length"] == 243
    assert graph["trim_frames"]["inputs"]["length"] == 240
    assert graph["trim_audio"]["inputs"]["duration"] == 10.0
    assert graph["9"]["inputs"]["steps"] == 20


@pytest.mark.parametrize(
    "change",
    [
        {"segments": []},
        {"segments": [{"prompt": "", "seconds": 5}]},
        {"segments": [{"prompt": "hello", "seconds": 15}]},
        {"segments": [{"prompt": "hello", "seconds": True}]},
        {"segments": [{"prompt": "hello", "seconds": 10}] * 31},
        {"continuity": "invalid"},
        {"seed": True},
    ],
)
def test_long_video_invalid_input_has_no_side_effects(long_video, change):
    _, fake, service, payload = long_video
    with pytest.raises(ValueError):
        service.submit({**payload, **change})
    assert not fake.sent
    assert not service.list_jobs()


def test_long_video_unknown_submission_is_not_resent(long_video, monkeypatch):
    _, fake, service, payload = long_video
    original = fake.request

    def lose_response(method, path, body=None):
        result = original(method, path, body)
        if path == "/prompt":
            raise httpx.ReadTimeout("lost response")
        return result

    monkeypatch.setattr(fake, "request", lose_response)
    job = service.submit(payload)
    assert job["status"] == "unknown"
    service.refresh()
    assert service.get_job(job["id"])["status"] == "queued"
    assert len(fake.sent) == 1


def test_long_video_blocks_other_generations(long_video):
    _, _, service, payload = long_video
    service.submit(payload)
    waiting = service.submit({"id": str(uuid4()), "workflow": "moss", "prompt": "fox"})
    assert waiting["status"] == "waiting"
    assert waiting["queue_position"] == 1


def test_long_video_resume_does_not_resubmit_unknown_task(long_video):
    _, fake, service, payload = long_video
    job = service.submit(payload)
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    assert service.get_job(job["id"])["status"] == "unknown"
    with pytest.raises(ValueError):
        service.long_video.action(job["id"], "resume")
    assert len(fake.sent) == 1


def complete_stage(fake, service, job, index):
    current = service.get_job(job["id"])
    segment = current["segments"][index]
    prefix = f"minimax-mobile/{job['id']}"
    folder = service.roots["output"] / job["id"]
    folder.mkdir(exist_ok=True)
    video = f"result_s{index}_a{segment['attempt']}_00001_.mp4"
    tail = f"tail_s{index}_a{segment['attempt']}_00001_.png"
    (folder / video).write_bytes(b"video")
    (folder / tail).write_bytes(image_bytes((512, 512)))
    fake.records[segment["backend_id"]] = {
        "status": {"completed": True},
        "outputs": {
            "92": {"images": [{"type": "output", "subfolder": prefix, "filename": video}]},
            "save_tail": {"images": [{"type": "output", "subfolder": prefix, "filename": tail}]},
        },
    }
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()


def test_long_video_main_path_stages_tail_and_final(long_video, monkeypatch):
    _, fake, service, payload = long_video
    monkeypatch.setattr(
        "minimax.long_video.MediaProbe.video",
        lambda path, **kw: (512, 512, 10 if "final" in path.name else 5),
    )

    def assemble(paths, output):
        assert len(paths) == 2
        output.write_bytes(b"final")

    monkeypatch.setattr("minimax.long_video.LongVideo.assemble", staticmethod(assemble))
    job = service.submit(payload)
    complete_stage(fake, service, job, 0)
    stage = service.get_job(job["id"])
    assert stage["segments"][0]["status"] == "completed"
    assert len(fake.sent) == 2
    assert fake.sent[1]["prompt"]["load"]["inputs"]["image"].endswith(" [output]")
    complete_stage(fake, service, job, 1)
    result = service.get_job(job["id"])
    assert result["status"] == "completed"
    assert len(result["outputs"]) == 3
    assert service.file_path(result["final_id"]).read_bytes() == b"final"
    assert service.file_path(payload["target_id"]).is_file()


def test_long_video_malformed_output_cannot_complete_or_advance(long_video):
    _, fake, service, payload = long_video
    job = service.submit(payload)
    backend = job["segments"][0]["backend_id"]
    fake.records[backend] = {"status": {"completed": True}, "outputs": {}}
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    assert service.get_job(job["id"])["status"] == "failed"
    assert len(fake.sent) == 1


def test_long_video_stop_prevents_next_stage(long_video, monkeypatch):
    _, fake, service, payload = long_video
    monkeypatch.setattr("minimax.long_video.MediaProbe.video", lambda *a, **kw: (512, 512, 5))
    job = service.submit(payload)
    service.long_video.action(job["id"], "stop")
    complete_stage(fake, service, job, 0)
    assert service.get_job(job["id"])["status"] == "failed"
    assert len(fake.sent) == 1


def test_long_video_rejects_foreign_tail_path(long_video):
    _, fake, service, payload = long_video
    job = service.submit(payload)
    backend = job["segments"][0]["backend_id"]
    record = {
        "status": {"completed": True},
        "outputs": {
            "92": {"images": [{"type": "output", "subfolder": "foreign", "filename": "result.mp4"}]}
        },
    }
    fake.records[backend] = copy.deepcopy(record)
    service.refresh()
    assert service.get_job(job["id"])["status"] == "failed"


def test_long_video_bad_queue_does_not_allow_duplicate_generation(long_video):
    _, fake, service, payload = long_video
    job = service.submit(payload)
    fake.queue = {"queue_running": []}
    service.refresh()
    assert service.get_job(job["id"])["status"] in service.ACTIVE
    with pytest.raises(ValueError):
        service.long_video.action(job["id"], "resume")
    assert len(fake.sent) == 1


def test_long_video_merge_failure_keeps_completed_segments(long_video, monkeypatch):
    _, fake, service, payload = long_video
    monkeypatch.setattr("minimax.long_video.MediaProbe.video", lambda *a, **kw: (512, 512, 5))

    def fail(*args):
        raise OSError("encoder unavailable")

    monkeypatch.setattr("minimax.long_video.LongVideo.assemble", staticmethod(fail))
    job = service.submit(payload)
    complete_stage(fake, service, job, 0)
    complete_stage(fake, service, job, 1)
    result = service.get_job(job["id"])
    assert result["status"] == "failed"
    assert all(row["status"] == "completed" for row in result["segments"])
    assert len(result["outputs"]) == 2


def test_real_assemble_does_not_accumulate_aac_padding(tmp_path):
    from minimax.long_video import LongVideo

    source = tmp_path / "segment.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=32x32:r=24:d=0.5",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=32000:cl=stereo",
            "-t",
            "0.5",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )
    output = tmp_path / "final.mp4"
    LongVideo.assemble([source] * 24, output)
    data = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-of",
                "json",
                str(output),
            ]
        )
    )
    video = next(row for row in data["streams"] if row["codec_type"] == "video")
    audio = next(row for row in data["streams"] if row["codec_type"] == "audio")
    assert int(video["nb_frames"]) == 288
    assert abs(float(video["duration"]) - 12) < 0.001
    assert abs(float(audio["duration"]) - 12) < 0.001


def test_deleted_unknown_long_video_retires_after_confirmed_backend_loss(long_video):
    _, fake, service, payload = long_video
    job = service.submit(payload)
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    assert service.get_job(job["id"])["status"] == "unknown"
    service.delete_jobs([job["id"]])
    service.refresh()
    assert service.get_job(job["id"])["status"] == "deleted"
    assert not service.active_jobs()
    assert service.file_path(payload["target_id"]).is_file()


def test_long_video_route_accepts_maximum_unicode_storyboard(long_video, monkeypatch):
    config, fake, _, payload = long_video
    app = create_app(config, fake, poll=False)
    service = app.state.service
    monkeypatch.setattr(service.lip_sync, "require_model", lambda model: None)
    picture = service.upload(image_bytes((512, 512)), "portrait.png")
    body = {
        **payload,
        "target_id": picture["id"],
        "segments": [{"prompt": "中" * 2000, "seconds": 10}] * 30,
    }
    with TestClient(app) as client:
        assert client.post("/api/long-videos", json=body).status_code == 401
        response = client.post("/api/login", json={"password": config.password})
        headers = {"x-csrf-token": response.json()["csrf_token"]}
        response = client.post("/api/long-videos", json=body, headers=headers)
        assert response.status_code == 200, response.text
        assert len(response.json()["segments"]) == 30


@pytest.mark.parametrize("seconds,last_kept_frame", [(5, 119), (10, 239)])
def test_original_reference_mode_anchors_both_ends(long_video, seconds, last_kept_frame):
    _, fake, service, payload = long_video
    service.submit(
        {
            **payload,
            "continuity": "reference",
            "segments": [{"prompt": "A woman turns slowly.", "seconds": seconds}],
        }
    )
    graph = fake.sent[0]["prompt"]
    assert graph["104"]["inputs"]["first_frame"] == ["resize", 0]
    end = graph["anchor_end"]["inputs"]
    assert end["image"] == ["resize", 0]
    assert end["frame_idx"] == graph["tail"]["inputs"]["batch_index"] == last_kept_frame
    assert graph["16"]["inputs"]["conditioning"] == ["anchor_end", 0]


def test_resume_increments_public_revision(long_video):
    _, fake, service, payload = long_video
    job = service.submit(payload)
    assert job["revision"] == 0
    backend = job["segments"][0]["backend_id"]
    fake.records[backend] = {"status": {"status_str": "error"}}
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    resumed = service.long_video.action(job["id"], "resume")
    assert resumed["revision"] == 1
    assert resumed["status"] == "queued"


def test_redo_seed_does_not_reuse_neighbor_generation(long_video, monkeypatch):
    _, fake, service, payload = long_video
    monkeypatch.setattr(
        "minimax.long_video.MediaProbe.video",
        lambda path, **kw: (512, 512, 10 if "final" in path.name else 5),
    )
    monkeypatch.setattr(
        "minimax.long_video.LongVideo.assemble",
        staticmethod(lambda paths, output: output.write_bytes(b"final")),
    )
    monkeypatch.setattr("minimax.long_video.secrets.randbelow", lambda maximum: 43)
    job = service.submit({**payload, "continuity": "reference"})
    complete_stage(fake, service, job, 0)
    complete_stage(fake, service, job, 1)
    redone = service.long_video.action(job["id"], "redo", 0)
    assert redone["segments"][0]["seed"] not in {42, 43}
    assert redone["segments"][1]["seed"] == 43
    assert redone["segments"][1]["status"] == "completed"
