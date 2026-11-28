"""手动上传长视频只登记资产，选择换头后自动分段。"""

import subprocess

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


def test_manual_video_upload_keeps_name_origin_and_does_not_create_job(setup, tmp_path):
    config, fake, _ = setup
    path = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=64x48:r=24",
            "-t",
            "27",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    content = path.read_bytes()
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert (
            client.post("/api/assets/video", files={"file": ("样片.mp4", content)}).status_code
            == 401
        )
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        assert (
            client.post(
                "/api/files", files={"file": ("样片.mp4", content)}, headers=headers
            ).status_code
            == 409
        )
        reply = client.post(
            "/api/assets/video", files={"file": ("两党共识_核心样片.mp4", content)}, headers=headers
        )
        assert reply.status_code == 200, reply.text
        file = reply.json()
        assert file["name"] == "两党共识_核心样片.mp4"
        assert file["duration"] == 27
        assert file["origin"] == "user"
        page = client.get("/api/assets?origin=user&media_type=video&source=input").json()
        assert any(
            a["id"] == file["id"] and not a["job_ids"] and a["can_delete"] for a in page["assets"]
        )
        assert client.get("/api/jobs").json()["jobs"] == []
        reference = client.post(
            "/api/files", files={"file": ("ref.png", image_bytes())}, headers=headers
        ).json()
        job = client.post(
            "/api/jobs",
            json=job_payload(
                workflow="video_head_swap", target_id=file["id"], reference_id=reference["id"]
            ),
            headers=headers,
        )
        assert job.status_code == 200, job.text
        assert job.json()["status"] == "queued"
        assert sum(s["frames"] for s in job.json()["segments"]) == 27 * 24
        assert job.json()["target_id"] == file["id"]
        assert len(fake.sent) == 1
