from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_audio_reference_http import recording
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup


def test_live_api_requires_session_csrf_and_validated_source(setup, monkeypatch):
    config, comfy, _ = setup
    app = create_app(config, comfy, poll=False)
    service = app.state.service
    monkeypatch.setattr(
        service.live_avatar, "capabilities", lambda: {"available": True, "llm_available": False}
    )
    monkeypatch.setattr(
        service.live_avatar,
        "submit",
        lambda payload: {"id": payload["id"], "workflow": "live_avatar", "status": "queued"},
    )
    with TestClient(app) as client:
        assert client.get("/api/live-avatars/capabilities").status_code == 401
        token = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        assert client.get("/api/live-avatars/capabilities").json()["llm_available"] is False
        body = {"id": str(uuid4()), "workflow": "live_avatar", "prompt": "正文", "instruct": "音色"}
        assert client.post("/api/live-avatars", json=body).status_code == 403
        headers = {"x-csrf-token": token}
        assert (
            client.post(
                "/api/live-avatars", json={**body, "live_source": "other"}, headers=headers
            ).status_code
            == 422
        )
        assert client.post("/api/live-avatars", json=body, headers=headers).status_code == 200


@pytest.mark.parametrize("mode", [None, "reference"])
def test_real_http_submission_preserves_voice_fields_and_legacy_default(setup, monkeypatch, mode):
    config, comfy, _ = setup
    app = create_app(config, comfy, poll=False)
    service = app.state.service
    monkeypatch.setattr(service.live_avatar.runner, "require_ready", lambda: None)
    monkeypatch.setattr(service.live_avatar, "_generate", lambda *args: None)
    image = service.upload(image_bytes((512, 512)), "face.png")
    reference = service.upload(recording(), "reference.wav")
    body = {
        "id": str(uuid4()),
        "workflow": "live_avatar",
        "prompt": "验收口播正文。",
        "target_id": image["id"],
        "instruct": "清晰女声",
    }
    if mode:
        body.update(
            voice_mode=mode, reference_id=reference["id"], reference_text="参考音文字", instruct=""
        )
    with TestClient(app) as client:
        token = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        response = client.post("/api/live-avatars", json=body, headers={"X-CSRF-Token": token})
        assert response.status_code == 200, response.text
        job = client.get(f"/api/jobs/{body['id']}").json()
        assert job["voice_mode"] == (mode or "description")
        if mode:
            assert job["reference_id"] == reference["id"]
            assert job["reference_text"] == "参考音文字" and job["instruct"] == ""
            assert {f["id"] for f in job["inputs"]} == {image["id"], reference["id"]}
