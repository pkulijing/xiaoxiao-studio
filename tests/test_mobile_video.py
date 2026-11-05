"""视频媒体生命周期与单图入口的契约。"""

import json
import sqlite3
import subprocess

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


def stub_video(monkeypatch, *, duration=5):
    from minimax.media_probe import MediaProbe

    monkeypatch.setattr(MediaProbe, "video", lambda path: (1024, 576, float(duration)))


def finish_video(config, fake, service, job, *, content=b"video-bytes"):
    directory = config.comfy_dir / "output/minimax-mobile" / job["id"]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "result_00001_.mp4").write_bytes(content)
    fake.records[job["id"]] = {
        "status": {"completed": True, "status_str": "success"},
        "outputs": {
            "save": {
                "images": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.mp4",
                    }
                ],
                "animated": [True],
            }
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    return service.get_job(job["id"])


@pytest.mark.parametrize("workflow", ["i2i", "i2v"])
def test_single_image_submission_persists_parameters(setup, workflow):
    _, fake, service = setup
    photo = service.upload(image_bytes((64, 48)), "input.png")
    job = service.submit(job_payload(workflow=workflow, target_id=photo["id"]))
    assert job["status"] == "queued"
    assert job["inputs"][0]["id"] == photo["id"]
    assert job["seconds"] == 5
    assert job["aspect"] == "square"
    assert job["fast"] is True
    graph = fake.sent[-1]["prompt"]
    load = [node for node in graph.values() if node["class_type"] == "LoadImage"]
    assert len(load) == 1
    assert load[0]["inputs"]["image"] == f"minimax-mobile/{photo['name']}"


@pytest.mark.parametrize("workflow", ["i2i", "i2v"])
def test_single_image_requires_input_and_prompt(setup, workflow):
    _, _, service = setup
    with pytest.raises(ValueError):
        service.submit(job_payload(workflow=workflow))
    photo = service.upload(image_bytes(), "a.png")
    with pytest.raises(ValueError):
        service.submit(job_payload(workflow=workflow, target_id=photo["id"], prompt=" "))


def test_video_roundtrip_restart_reuse_rejection_and_cleanup(setup, monkeypatch):
    config, fake, service = setup
    stub_video(monkeypatch)
    photo = service.upload(image_bytes(), "input.png")
    payload = job_payload(workflow="i2v", target_id=photo["id"], seconds=5)
    job = service.submit(payload)
    assert service.submit(payload)["id"] == job["id"]
    assert len(fake.sent) == 1
    with pytest.raises(ValueError):
        service.delete_job_files(job["id"])
    job = finish_video(config, fake, service, job)
    assert job["status"] == "completed", job
    video = job["outputs"][0]
    assert video["media_type"] == "video/mp4"
    assert video["duration"] == 5
    assert (video["width"], video["height"]) == (1024, 576)
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["outputs"] == job["outputs"]
    with pytest.raises(ValueError, match="图片"):
        restored.reuse(video["id"])
    with pytest.raises(ValueError):
        restored.submit(job_payload(workflow="i2v", target_id=video["id"]))
    path = restored.file_path(video["id"])
    assert path.read_bytes() == b"video-bytes"
    assert restored.delete_job_files(job["id"])["deleted"]
    assert not path.exists()
    assert restored.delete_job_files(job["id"])["deleted"]
    restored.close()


def test_video_api_mime_range_and_auth(setup, monkeypatch):
    config, fake, _ = setup
    stub_video(monkeypatch)
    with TestClient(create_app(config, fake, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        photo = client.post(
            "/api/files", files={"file": ("a.png", image_bytes())}, headers=headers
        ).json()
        reply = client.post(
            "/api/jobs", json=job_payload(workflow="i2v", target_id=photo["id"]), headers=headers
        )
        assert reply.status_code == 200, reply.text
        job = finish_video(config, fake, client.app.state.service, reply.json())
        url = "/api/files/" + job["outputs"][0]["id"]
        result = client.get(url)
        assert result.headers["content-type"] == "video/mp4"
        assert result.content == b"video-bytes"
        partial = client.get(url, headers={"Range": "bytes=0-4"})
        assert partial.status_code == 206
        assert partial.content == b"video"
        assert "attachment" in client.get(url + "?download=true").headers["content-disposition"]
        assert "media-src 'self'" in result.headers["content-security-policy"]
        client.post("/api/logout", headers=headers)
        assert client.get(url, headers={"Range": "bytes=0-4"}).status_code == 401


@pytest.mark.parametrize("seconds", [1, 9, 2.5, True, "5", None])
def test_api_rejects_invalid_video_seconds(setup, seconds):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        reply = client.post(
            "/api/jobs",
            json=job_payload(workflow="i2v", seconds=seconds),
            headers={"X-CSRF-Token": csrf},
        )
        assert reply.status_code == 422
        assert not fake.sent


def test_video_history_loss_recovers_registered_media_without_resubmit(setup, monkeypatch):
    config, fake, service = setup
    stub_video(monkeypatch)
    photo = service.upload(image_bytes(), "a.png")
    job = service.submit(job_payload(workflow="i2v", target_id=photo["id"]))
    finish_video(config, fake, service, job)
    service.db.execute("DELETE FROM refs WHERE role='outputs'")
    fake.records.clear()
    job.update(status="queued")
    service._save(job)
    service.refresh()
    recovered = service.get_job(job["id"])
    assert recovered["status"] == "unknown"
    assert recovered["outputs"][0]["media_type"] == "video/mp4"
    assert len(fake.sent) == 1


@pytest.mark.parametrize("fault", ["probe", "duration"])
def test_invalid_completed_video_is_failed_and_can_be_cleaned(setup, monkeypatch, fault):
    from minimax.media_probe import MediaProbe

    config, fake, service = setup
    if fault == "probe":

        def broken(path):
            raise ValueError("视频无法读取")

        monkeypatch.setattr(MediaProbe, "video", broken)
    else:
        stub_video(monkeypatch, duration=8.71)
    photo = service.upload(image_bytes(), "a.png")
    job = service.submit(job_payload(workflow="i2v", target_id=photo["id"]))
    job = finish_video(config, fake, service, job)
    assert job["status"] == "failed"
    assert job["error"]
    assert service.delete_job_files(job["id"])["deleted"]
    assert not list((config.comfy_dir / "output/minimax-mobile" / job["id"]).glob("*.mp4"))


def test_old_database_files_gain_image_defaults(setup):
    config, fake, service = setup
    photo = service.upload(image_bytes(), "a.png")
    service.close()
    with sqlite3.connect(config.data_dir / "mobile.sqlite3") as db:
        # 用旧版列结构重建文件表，模拟已有网页数据。
        db.execute("ALTER TABLE files RENAME TO previous_files")
        db.execute(
            "CREATE TABLE files(id TEXT PRIMARY KEY, kind TEXT, path TEXT UNIQUE, name TEXT, width INTEGER, height INTEGER, deleted INTEGER DEFAULT 0)"
        )
        db.execute(
            "INSERT INTO files SELECT id,kind,path,name,width,height,deleted FROM previous_files"
        )
        db.execute("DROP TABLE previous_files")
    restored = MobileService(config, fake)
    file = restored.unused_uploads()[0]
    assert file["id"] == photo["id"]
    assert file["media_type"] == "image/png"
    assert file["duration"] is None
    restored.close()


def test_probe_checks_real_command_and_streams(tmp_path, monkeypatch):
    from minimax.media_probe import MediaProbe

    path = tmp_path / "a.mp4"
    seen = []

    def run(args, **kwargs):
        seen.append((args, kwargs))
        return subprocess.CompletedProcess(
            args,
            0,
            json.dumps(
                {
                    "streams": [
                        {
                            "codec_type": "video",
                            "codec_name": "h264",
                            "width": 64,
                            "height": 32,
                            "duration": "5.0",
                        },
                        {"codec_type": "audio", "duration": "5.0"},
                    ],
                    "format": {"duration": "5.0"},
                }
            ),
            "",
        )

    monkeypatch.setattr(subprocess, "run", run)
    assert MediaProbe.video(path) == (64, 32, 5.0)
    args, options = seen[0]
    assert args[0] == "ffprobe"
    assert args[-1] == str(path)
    assert options["timeout"] <= 10
    assert options["check"] is True
    assert not options.get("shell")


@pytest.mark.parametrize("fault", ["timeout", "missing", "exit", "invalid", "no-audio"])
def test_probe_errors_are_explicit(tmp_path, monkeypatch, fault):
    from minimax.media_probe import MediaProbe

    def run(args, **kwargs):
        if fault == "timeout":
            raise subprocess.TimeoutExpired(args, 5)
        if fault == "missing":
            raise FileNotFoundError("ffprobe")
        if fault == "exit":
            raise subprocess.CalledProcessError(1, args)
        value = (
            "bad"
            if fault == "invalid"
            else json.dumps(
                {"streams": [{"codec_type": "video", "width": 64, "height": 32, "duration": "5"}]}
            )
        )
        return subprocess.CompletedProcess(args, 0, value, "")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="视频|ffprobe"):
        MediaProbe.video(tmp_path / "x.mp4")


def test_failed_execution_with_corrupt_video_remains_failed_and_cleanable(setup, monkeypatch):
    from minimax.media_probe import MediaProbe

    config, fake, service = setup

    def broken(path):
        raise ValueError("视频不完整")

    monkeypatch.setattr(MediaProbe, "video", broken)
    photo = service.upload(image_bytes(), "a.png")
    job = service.submit(job_payload(workflow="i2v", target_id=photo["id"]))
    folder = config.comfy_dir / "output/minimax-mobile" / job["id"]
    folder.mkdir(parents=True)
    (folder / "result_00001_.mp4").write_bytes(b"broken")
    fake.records[job["id"]] = {
        "status": {
            "status_str": "error",
            "messages": [["execution_error", {"exception_message": "encoding failed"}]],
        },
        "outputs": {},
    }
    service.refresh()
    failed = service.get_job(job["id"])
    assert failed["status"] == "failed"
    assert "encoding failed" in failed["error"]
    assert service.delete_job_files(job["id"])["deleted"]
