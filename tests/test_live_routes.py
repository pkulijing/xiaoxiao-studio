from uuid import uuid4

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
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
