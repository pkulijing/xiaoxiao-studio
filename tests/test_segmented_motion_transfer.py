"""长视频动作迁移自动分段、尾帧续接、恢复停止与全流程验收测试。"""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from minimax.head_swap_media import VideoInfo
from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from minimax.motion_transfer_media import MotionTransferMedia
from minimax.segmented_motion_transfer_media import SegmentedMotionTransferMedia
from tests.test_mobile_motion_transfer import make_mp4
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup
from tests.test_wan_animate_workflow import full_object_info


def run(*args):
    return subprocess.run(args, capture_output=True, check=True, timeout=30).stdout


def make_testsrc(path: Path, *, seconds=5.0, fps=24, audio=False, width=160, height=96):
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={width}x{height}:rate={fps}",
    ]
    if audio:
        args += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    args += ["-t", str(seconds), "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p"]
    if audio:
        args += ["-c:a", "aac", "-shortest"]
    else:
        args += ["-an"]
    args.append(str(path))
    run(*args)
    return path


def metadata(path: Path):
    return json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)))[
        "streams"
    ]


@pytest.mark.parametrize(
    "frames,expected",
    [
        (24, [(0, 24, 0)]),
        (81, [(0, 81, 0)]),
        (82, [(0, 41, 0), (41, 41, 1)]),
        (100, [(0, 50, 0), (50, 50, 1)]),
        (101, [(0, 81, 0), (81, 20, 1)]),
        (161, [(0, 81, 0), (81, 80, 1)]),
        (162, [(0, 81, 0), (81, 40, 1), (121, 41, 1)]),
        (180, [(0, 81, 0), (81, 49, 1), (130, 50, 1)]),
        (216, [(0, 81, 0), (81, 80, 1), (161, 55, 1)]),
        (1440, [(0, 81, 0)] + [(81 + i * 80, 80, 1) for i in range(16)] + [(1361, 79, 1)]),
    ],
)
def test_plan_covers_every_frame_with_balanced_tail_and_overlap(frames, expected):
    info = VideoInfo(
        480, 768, frames / 24, False, frames, MotionTransferMedia.align_frames(min(frames, 81))
    )
    plan = SegmentedMotionTransferMedia.plan(info)
    assert [(s["start_frame"], s["frames"], s["overlap"]) for s in plan] == expected
    assert [s["index"] for s in plan] == list(range(len(expected)))
    assert [
        i for s in plan for i in range(s["start_frame"], s["start_frame"] + s["frames"])
    ] == list(range(frames))
    assert all(s["seconds"] == s["frames"] / 24 for s in plan)
    assert all(s["frames"] <= 81 - s["overlap"] for s in plan)
    if len(plan) > 1:
        assert plan[-1]["frames"] >= SegmentedMotionTransferMedia.MIN_TAIL_FRAMES


def test_inspect_duration_bounds(tmp_path):
    short_ok = make_mp4(tmp_path / "1s.mp4", width=480, height=768, seconds=1.0, audio=False)
    assert SegmentedMotionTransferMedia.inspect(short_ok).frame_count == 24

    too_short = make_mp4(tmp_path / "short.mp4", width=480, height=768, seconds=0.5, audio=False)
    with pytest.raises(ValueError, match="1～60"):
        SegmentedMotionTransferMedia.inspect(too_short)

    long_ok = make_mp4(tmp_path / "60s.mp4", width=480, height=768, seconds=60.0, audio=False)
    assert SegmentedMotionTransferMedia.inspect(long_ok).frame_count == 1440

    too_long = make_mp4(tmp_path / "61s.mp4", width=480, height=768, seconds=60.5, audio=False)
    with pytest.raises(ValueError, match="1～60"):
        SegmentedMotionTransferMedia.inspect(too_long)


@pytest.mark.parametrize("audio", [False, True])
def test_prepare_with_overlap_and_assemble_timeline(tmp_path, audio):
    # 5.0s = 120 frames -> [81 (overlap=0), 39 (overlap=1)]
    source = make_testsrc(
        tmp_path / "src.mp4", seconds=5.0, fps=30, audio=audio, width=320, height=480
    )
    info = SegmentedMotionTransferMedia.inspect(source)
    plan = SegmentedMotionTransferMedia.plan(info)
    assert [(s["start_frame"], s["frames"], s["overlap"]) for s in plan] == [
        (0, 81, 0),
        (81, 39, 1),
    ]

    segment_outputs = []
    for seg in plan:
        prep_path = tmp_path / f"prep_{seg['index']}.mp4"
        prep_info = SegmentedMotionTransferMedia.prepare(source, prep_path, seg)
        assert prep_info.frame_count == seg["frames"]
        assert prep_info.has_audio is False
        read_frames = seg["frames"] + seg["overlap"]
        assert prep_info.sample_frames == MotionTransferMedia.align_frames(read_frames)
        streams = metadata(prep_path)
        assert len(streams) == 1
        assert int(streams[0]["nb_frames"]) == prep_info.sample_frames
        assert streams[0]["r_frame_rate"] == "24/1"

        # Simulate ComfyUI ImageFromBatch(batch_index=overlap, length=frames)
        trimmed = tmp_path / f"trim_{seg['index']}.mp4"
        run(
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(prep_path),
            "-vf",
            f"trim=start_frame={seg['overlap']}:end_frame={seg['overlap'] + seg['frames']},setpts=PTS-STARTPTS",
            "-frames:v",
            str(seg["frames"]),
            "-an",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            str(trimmed),
        )
        segment_outputs.append(trimmed)

    final = tmp_path / "final.mp4"
    SegmentedMotionTransferMedia.assemble(segment_outputs, source, final, info.frame_count, audio)
    streams = metadata(final)
    assert int(next(s for s in streams if s["codec_type"] == "video")["nb_frames"]) == 120
    assert any(s["codec_type"] == "audio" for s in streams) is audio

    expected_gray = run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(source),
        "-vf",
        "fps=24,scale=16:24",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
    )
    actual_gray = run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(final),
        "-vf",
        "scale=16:24",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
    )
    assert len(actual_gray) == len(expected_gray)
    assert (
        sum(abs(a - b) for a, b in zip(actual_gray, expected_gray, strict=True)) / len(actual_gray)
        < 4
    )


@pytest.fixture
def segmented_motion(setup, monkeypatch):
    config, fake, service = setup
    object_info = full_object_info()
    original_request = fake.request

    def request(method, path, payload=None):
        if method == "GET" and path == "/object_info":
            return object_info
        return original_request(method, path, payload)

    fake.request = request
    info = VideoInfo(480, 768, 9.0, True, 216, 81)
    source = service._path({"kind": "input", "path": "dance_9s.mp4"})
    source.write_bytes(b"long-dance-source")
    video = service._register("input", "dance_9s.mp4", 480, 768, "video/mp4", info.duration)
    picture = service.upload(image_bytes(), "char.png")
    monkeypatch.setattr(
        "minimax.segmented_motion_transfer_media.SegmentedMotionTransferMedia.inspect",
        lambda *a, **kw: info,
    )
    payload = job_payload(
        workflow="video_motion_transfer",
        target_id=video["id"],
        reference_id=picture["id"],
        prompt="  ruined city stage  ",
        seed=42,
    )
    return SimpleNamespace(config=config, fake=fake, service=service, info=info, payload=payload)


def mock_segmented_media(monkeypatch):
    def prepare(source, destination, segment):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"prepared-segment")
        frames = segment["frames"]
        sample_frames = MotionTransferMedia.align_frames(frames + segment["overlap"])
        return VideoInfo(480, 768, frames / 24, False, frames, sample_frames)

    def assemble(paths, source, output, frames, has_audio):
        assert all(path.exists() for path in paths)
        assert source.read_bytes() == b"long-dance-source"
        output.write_bytes(b"final-motion")

    monkeypatch.setattr(
        "minimax.segmented_motion_transfer_media.SegmentedMotionTransferMedia.prepare", prepare
    )
    monkeypatch.setattr(
        "minimax.segmented_motion_transfer_media.SegmentedMotionTransferMedia.assemble", assemble
    )
    monkeypatch.setattr(
        "minimax.media_probe.MediaProbe.head_swap",
        lambda path, expected_frames, expected_audio: (480, 768, expected_frames / 24),
    )


def complete_motion_segment(env, job, *, save_tail=True):
    segment = job["segments"][job["current_index"]]
    is_last = segment["index"] == len(job["segments"]) - 1
    tag = f"s{segment['index']}_a{segment['attempt']}_"
    folder = env.config.comfy_dir / "output/minimax-mobile" / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    vid_name = f"result_{tag}00001_.mp4"
    (folder / vid_name).write_bytes(b"segment-mp4")
    outputs = {
        "92": {
            "images": [
                {"type": "output", "subfolder": f"minimax-mobile/{job['id']}", "filename": vid_name}
            ]
        }
    }
    if not is_last and save_tail:
        tail_name = f"tail_{tag}00001_.png"
        (folder / tail_name).write_bytes(image_bytes((48, 48)))
        outputs["save_tail"] = {
            "images": [
                {
                    "type": "output",
                    "subfolder": f"minimax-mobile/{job['id']}",
                    "filename": tail_name,
                }
            ]
        }
    env.fake.queue = {"queue_running": [], "queue_pending": []}
    env.fake.records[segment["backend_id"]] = {"status": {"completed": True}, "outputs": outputs}
    env.service.refresh()
    return env.service.get_job(job["id"])


def test_long_motion_transfer_chains_continue_motion_and_cleans_up(segmented_motion, monkeypatch):
    mock_segmented_media(monkeypatch)
    env = segmented_motion
    with env.service.origins.using("development"):
        job = env.service.submit(env.payload)
    assert job["status"] == "queued"
    assert [(s["start_frame"], s["frames"], s["overlap"]) for s in job["segments"]] == [
        (0, 81, 0),
        (81, 80, 1),
        (161, 55, 1),
    ]
    g0 = env.fake.sent[0]["prompt"]
    assert "continue_motion" not in g0["16"]["inputs"]
    assert g0["26"]["inputs"]["batch_index"] == 0
    assert g0["26"]["inputs"]["length"] == 81
    assert g0["save_tail"]["inputs"]["filename_prefix"] == f"minimax-mobile/{job['id']}/tail_s0_a0"

    # Verify ComfyProgress maps current segment backend_id
    env.service.progress.set_connected(True)
    env.service.progress.consume(
        {
            "type": "progress",
            "data": {
                "prompt_id": job["segments"][0]["backend_id"],
                "node": "21",
                "value": 4,
                "max": 10,
            },
        }
    )
    snap = env.service.progress.snapshot({**job, "graph": g0})
    assert snap["phase"] == "sampling" and snap["value"] == 4 and snap["max"] == 10

    job = complete_motion_segment(env, job)
    assert len(env.fake.sent) == 2
    g1 = env.fake.sent[1]["prompt"]
    assert (
        g1["27"]["inputs"]["image"] == f"minimax-mobile/{job['id']}/tail_s0_a0_00001_.png [output]"
    )
    assert g1["16"]["inputs"]["continue_motion"] == ["27", 0]
    assert g1["26"]["inputs"]["batch_index"] == 1
    assert g1["26"]["inputs"]["length"] == 80
    assert g1["save_tail"]["inputs"]["filename_prefix"] == f"minimax-mobile/{job['id']}/tail_s1_a0"

    job = complete_motion_segment(env, job)
    assert len(env.fake.sent) == 3
    g2 = env.fake.sent[2]["prompt"]
    assert (
        g2["27"]["inputs"]["image"] == f"minimax-mobile/{job['id']}/tail_s1_a0_00001_.png [output]"
    )
    assert g2["26"]["inputs"]["batch_index"] == 1
    assert g2["26"]["inputs"]["length"] == 55
    assert "save_tail" not in g2

    job = complete_motion_segment(env, job)
    assert job["status"] == "completed"
    assert job["seconds"] == 9.0
    assert len(job["outputs"]) == 4
    assert job["final_id"] in {o["id"] for o in job["outputs"]}
    assert all(o["origin"] == "development" for o in job["outputs"])

    out_dir = env.config.comfy_dir / "output/minimax-mobile" / job["id"]
    assert not list(out_dir.glob("tail_*.png"))
    in_dir = env.config.comfy_dir / "input/minimax-mobile" / job["id"]
    assert not in_dir.exists()


def test_stop_and_failed_preserve_tail_png_for_resume_and_cleanup_on_delete(
    segmented_motion, monkeypatch
):
    mock_segmented_media(monkeypatch)
    env = segmented_motion
    job = env.service.submit(env.payload)
    env.service.segmented_motion_transfer.action(job["id"], "stop")
    job = complete_motion_segment(env, job)
    assert job["status"] == "failed"
    assert job["segments"][0]["status"] == "completed"
    out_dir = env.config.comfy_dir / "output/minimax-mobile" / job["id"]
    assert (out_dir / "tail_s0_a0_00001_.png").exists()

    # Resume continues cleanly using preserved tail_s0_a0_00001_.png
    resumed = env.service.segmented_motion_transfer.action(job["id"], "resume")
    assert resumed["current_index"] == 1
    assert resumed["revision"] == 1
    assert len(env.fake.sent) == 2

    # Simulate segment 1 error -> fail, preserve tail, then delete job -> cleans tail png too
    backend1 = resumed["segments"][1]["backend_id"]
    env.fake.records[backend1] = {"status": {"status_str": "error"}, "outputs": {}}
    env.service.refresh()
    failed = env.service.get_job(job["id"])
    assert failed["status"] == "failed"
    assert (out_dir / "tail_s0_a0_00001_.png").exists()

    deleted = env.service.delete_jobs([job["id"]])["results"][0]
    assert deleted["deleted"] is True
    assert not out_dir.exists()


def test_unknown_submit_never_resends_and_merge_failure_retries_only_finish(
    segmented_motion, monkeypatch
):
    mock_segmented_media(monkeypatch)
    env = segmented_motion
    original = env.fake.request

    def uncertain(method, path, payload=None):
        result = original(method, path, payload)
        if path == "/prompt":
            raise httpx.ReadTimeout("timeout")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(env.fake, "request", uncertain)
        job = env.service.submit(env.payload)
        assert job["status"] == "unknown"
        with pytest.raises(ValueError):
            env.service.segmented_motion_transfer.action(job["id"], "resume")

    restored = MobileService(env.config, env.fake)
    try:
        restored.refresh()
        current = restored.get_job(job["id"])
        assert current["status"] == "queued"
        assert len(env.fake.sent) == 1
    finally:
        restored.close()

    job = complete_motion_segment(env, current)
    job = complete_motion_segment(env, job)
    with monkeypatch.context() as patch:
        patch.setattr(
            "minimax.segmented_motion_transfer_media.SegmentedMotionTransferMedia.assemble",
            lambda *a, **kw: (_ for _ in ()).throw(ValueError("merge failed")),
        )
        job = complete_motion_segment(env, job)
    assert job["status"] == "failed"
    assert all(s["status"] == "completed" for s in job["segments"])

    job = env.service.segmented_motion_transfer.action(job["id"], "resume")
    assert job["status"] == "completed"
    assert len(env.fake.sent) == 3


def test_long_motion_reserves_gpu_between_segments_and_route_action(segmented_motion, monkeypatch):
    mock_segmented_media(monkeypatch)
    env = segmented_motion
    with TestClient(create_app(env.config, env.fake, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf, "X-MiniMax-Origin": "development"}
        res = client.post("/api/jobs", json=env.payload, headers=headers)
        assert res.status_code == 200, res.text
        job_id = res.json()["id"]

        env.fake.queue = {"queue_running": [], "queue_pending": []}
        other = client.post("/api/jobs", json=job_payload(), headers=headers)
        assert other.status_code == 200
        assert other.json()["status"] == "waiting"

        action_res = client.post(
            f"/api/video-motion-transfers/{job_id}/action",
            json={"action": "stop"},
            headers=headers,
        )
        assert action_res.status_code == 200
        assert action_res.json()["stop_requested"] is True
