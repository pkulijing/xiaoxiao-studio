"""音乐通过网站API提交、完成、播放下载和恢复的集成验证。"""

import wave

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import job_payload
from tests.test_mobile_service import setup as setup
from tests.test_music_workflow import native_info


@pytest.fixture
def music(setup, monkeypatch):
    config, fake, service = setup
    original = fake.request

    def request(method, path, payload=None):
        return native_info() if path == "/object_info" else original(method, path, payload)

    monkeypatch.setattr(fake, "request", request)
    return config, fake, service


def payload(**updates):
    return job_payload(
        workflow="music",
        prompt="acoustic pop",
        lyrics="[Verse]\n晚风吹过街角",
        music_seconds=30,
        **updates,
    )


def test_music_facade_output_and_recovery(music):
    config, fake, service = music
    request = payload()
    job = service.submit(request)
    assert job["status"] == "queued"
    assert job["music_model"] == "HeartMuLa 3B · happy-new-year"
    assert job["music_precision"] == "BF16 / codec FP32"
    assert job["music_seconds"] == 30
    assert job["lyrics"] == request["lyrics"]
    assert service.submit(request)["id"] == job["id"]
    assert len(fake.sent) == 1
    directory = config.comfy_dir / "output/minimax-mobile" / job["id"]
    directory.mkdir()
    with wave.open(str(directory / "result_00001_.wav"), "wb") as stream:
        stream.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\xe8\x03\xe8\x03" * (48000 * 30))
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "save": {
                "audio": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.wav",
                    }
                ]
            }
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    done = service.get_job(job["id"])
    assert done["status"] == "completed", done
    assert done["outputs"][0]["sample_rate"] == 48000
    assert done["outputs"][0]["channels"] == 2
    service.close()
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["lyrics"] == request["lyrics"]
    assert restored.get_job(job["id"])["outputs"] == done["outputs"]
    restored.close()


def test_music_api_auth_strict_fields_and_video_boundary(music):
    config, fake, _ = music
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.get("/api/music/capabilities").status_code == 401
        token = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": token}
        assert client.get("/api/music/capabilities").json()["available"]
        for field, value in (
            ("music_seconds", True),
            ("music_seconds", 29),
            ("music_seconds", 181),
            ("bpm", 120.5),
            ("seed", True),
        ):
            bad = {**payload(), field: value}
            assert client.post("/api/jobs", json=bad, headers=headers).status_code == 422
        assert (
            client.post(
                "/api/jobs", json=job_payload(workflow="i2v", seconds=60), headers=headers
            ).status_code
            == 422
        )
        reply = client.post("/api/jobs", json=payload(), headers=headers)
        assert reply.status_code == 200, reply.text
        assert reply.json()["music_seconds"] == 30


def test_unavailable_music_and_bad_input_do_not_queue(music, monkeypatch):
    _, fake, service = music
    monkeypatch.setattr(
        service, "music_capabilities", lambda: {"available": False, "reason": "权重未准备"}
    )
    with pytest.raises(ValueError, match="权重"):
        service.submit(payload())
    assert not fake.sent
    with pytest.raises(ValueError):
        service.submit({**payload(), "music_seconds": float("inf")})
    assert not fake.sent


def test_instrumental_does_not_persist_hidden_lyrics(music):
    _, fake, service = music
    job = service.submit(payload(music_mode="instrumental"))
    assert job["lyrics"] == ""
    assert fake.sent[-1]["prompt"]["audio"]["inputs"]["lyrics"] == "[Instrumental]"


@pytest.mark.parametrize("rate,expected", [(44100, "completed"), (32000, "failed")])
def test_minimax_uses_official_vocoder_rate_and_accepts_early_stop(
    music, monkeypatch, rate, expected
):
    config, fake, service = music
    monkeypatch.setattr(
        service,
        "music_capabilities",
        lambda: {
            "models": [{"id": "minimax3", "available": True}],
        },
    )
    job = service.submit(payload(music_engine="minimax3"))
    directory = config.comfy_dir / "output/minimax-mobile" / job["id"]
    directory.mkdir()
    with wave.open(str(directory / "result_00001_.wav"), "wb") as stream:
        stream.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(b"\xe8\x03\xe8\x03" * (rate * 10))
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "save": {
                "audio": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.wav",
                    },
                ]
            }
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    done = service.get_job(job["id"])
    assert done["status"] == expected, done.get("error")
    if expected == "completed":
        assert done["outputs"][0]["sample_rate"] == 44100
        assert done["outputs"][0]["duration"] == 10
