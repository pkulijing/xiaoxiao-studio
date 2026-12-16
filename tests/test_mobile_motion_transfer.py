"""动作迁移媒体预处理、能力接口、队列校验与输出回收契约。"""

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from minimax.media_probe import MediaProbe
from minimax.mobile_app import create_app
from minimax.motion_transfer_media import MotionTransferMedia
from minimax.result_names import ResultNames
from minimax.task_queue_validation import TaskQueueValidation
from minimax.wan_animate_workflow import WAN_ANIMATE_UNET
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup
from tests.test_wan_animate_workflow import full_object_info


def make_mp4(path: Path, *, width=640, height=960, seconds=2.5, audio=True):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=blue:s={width}x{height}:r=24:d={seconds}",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={seconds}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    else:
        cmd += ["-an"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture
def motion_setup(setup):
    config, fake, service = setup
    object_info = full_object_info()
    original_request = fake.request

    def request(method, path, payload=None):
        if method == "GET" and path == "/object_info":
            return object_info
        return original_request(method, path, payload)

    fake.request = request
    return config, fake, service


def test_motion_transfer_media_target_size_and_prepare(tmp_path):
    assert MotionTransferMedia.align_frames(48) == 49
    assert MotionTransferMedia.align_frames(60) == 61
    assert MotionTransferMedia.align_frames(81) == 81
    w, h = MotionTransferMedia.target_size(1080, 1920)
    assert w % 16 == 0 and h % 16 == 0
    assert max(w, h) <= 768 and w * h <= MotionTransferMedia.MAX_AREA

    src = make_mp4(tmp_path / "src.mp4", width=1080, height=1920, seconds=2.5, audio=True)
    dst = tmp_path / "prepared.mp4"
    info = MotionTransferMedia.prepare(src, dst)
    assert (info.width, info.height) == (w, h)
    assert info.frame_count == 60
    assert info.sample_frames == 61
    assert info.has_audio is True
    assert dst.exists()


def test_motion_transfer_media_rejects_too_long_clip(tmp_path):
    long_clip = make_mp4(tmp_path / "long.mp4", width=480, height=768, seconds=4.5, audio=False)
    with pytest.raises(ValueError, match="1～3.4"):
        MotionTransferMedia.inspect(long_clip)


def test_capabilities_endpoint_and_missing_model_rejection(setup, tmp_path):
    config, fake, service = setup
    original_request = fake.request
    fake.request = lambda method, path, payload=None: (
        {}
        if method == "GET" and path == "/object_info"
        else original_request(method, path, payload)
    )
    with TestClient(create_app(config, fake, poll=False)) as client:
        client.post("/api/login", json={"password": "test-password"})
        res = client.get("/api/motion-transfer/capabilities")
        assert res.status_code == 200
        assert res.json()["available"] is False

    src = make_mp4(tmp_path / "dance.mp4", width=480, height=768, seconds=2.0, audio=False)
    video = service.upload(src.read_bytes(), "dance.mp4")
    image = service.upload(image_bytes(), "char.png")
    with pytest.raises(ValueError, match="后端"):
        service._submit_now(
            job_payload(
                workflow="video_motion_transfer", target_id=video["id"], reference_id=image["id"]
            )
        )


def test_motion_transfer_submit_complete_and_cleanup(motion_setup, tmp_path, monkeypatch):
    config, fake, service = motion_setup
    src = make_mp4(tmp_path / "dance.mp4", width=480, height=768, seconds=2.0, audio=True)
    video = service.upload(src.read_bytes(), "dance.mp4")
    image = service.upload(image_bytes(), "char.png")

    validator = TaskQueueValidation(service)
    with pytest.raises(ValueError, match="动作视频请选择视频"):
        validator.validate(
            job_payload(
                workflow="video_motion_transfer", target_id=image["id"], reference_id=image["id"]
            )
        )

    normalized, protected = validator.validate(
        job_payload(
            workflow="video_motion_transfer",
            target_id=video["id"],
            reference_id=image["id"],
            prompt="",
        )
    )
    assert set(protected) == {video["id"], image["id"]}
    assert normalized["prompt"] == ""

    job = service._submit_now(
        job_payload(
            workflow="video_motion_transfer",
            target_id=video["id"],
            reference_id=image["id"],
            prompt="  Stage lighting ",
        )
    )
    assert len(fake.sent) == 1
    sent_id, sent_graph = fake.sent[0]["prompt_id"], fake.sent[0]["prompt"]
    assert sent_id == job["id"]
    assert sent_graph["1"]["inputs"]["unet_name"] == WAN_ANIMATE_UNET
    assert sent_graph["13"]["inputs"]["text"] == "Stage lighting"
    assert sent_graph["24"]["inputs"]["audio"] == ["7", 1]
    prepared = config.comfy_dir / "input" / job["prepared_video"]
    assert prepared.exists()

    out_dir = config.comfy_dir / "output/minimax-mobile" / job["id"]
    out_dir.mkdir(parents=True)
    make_mp4(out_dir / "result_00001_.mp4", width=480, height=768, seconds=2.0, audio=True)
    seen = []
    monkeypatch.setattr(
        MediaProbe,
        "head_swap",
        lambda path, expected_frames, expected_audio: (
            seen.append((expected_frames, expected_audio)) or (480, 768, 2.0)
        ),
    )
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "6": {
                "images": [
                    {"type": "input", "subfolder": "minimax-mobile", "filename": video["name"]}
                ]
            },
            "92": {
                "images": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.mp4",
                    }
                ]
            },
        },
    }
    service.refresh()
    done = service.get_job(job["id"])
    assert done["status"] == "completed", done
    assert len(done["outputs"]) == 1
    assert seen == [(48, True), (48, True)]
    assert not prepared.exists()
    assert ResultNames.context(done, "a.mp4", "video/mp4")[0] == "视频_动作迁移"


def test_task_queue_validation_accepts_up_to_60s_and_rejects_over_60s(motion_setup, tmp_path):
    _, fake, service = motion_setup
    validator = TaskQueueValidation(service)
    src_10s = make_mp4(tmp_path / "10s.mp4", width=480, height=768, seconds=10.0, audio=True)
    with src_10s.open("rb") as stream:
        video_10s = service.segmented_head_swap.upload(stream, "10s.mp4")
    image = service.upload(image_bytes(), "char.png")

    normalized, protected = validator.validate(
        job_payload(
            workflow="video_motion_transfer",
            target_id=video_10s["id"],
            reference_id=image["id"],
            prompt="",
        )
    )
    assert set(protected) == {video_10s["id"], image["id"]}
    assert fake.sent == []

    over_60s = make_mp4(tmp_path / "61s.mp4", width=480, height=768, seconds=61.0, audio=False)
    with over_60s.open("rb") as stream:
        video_61s = service.segmented_head_swap.upload(stream, "61s.mp4")
    with pytest.raises(ValueError, match="1～60"):
        validator.validate(
            job_payload(
                workflow="video_motion_transfer",
                target_id=video_61s["id"],
                reference_id=image["id"],
            )
        )
