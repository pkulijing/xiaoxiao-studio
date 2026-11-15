from uuid import uuid4

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup


def test_chat_routes_require_auth_csrf_and_bounded_input(setup, monkeypatch):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    chat = app.state.service.avatar_chat
    calls = []
    monkeypatch.setattr(
        chat,
        "send",
        lambda job, body: (
            calls.append(body)
            or {"id": job, "workflow": "avatar_chat", "status": "running", "graph": {}}
        ),
    )
    with TestClient(app) as client:
        url = f"/api/avatar-chats/{uuid4()}/turns"
        body = {"id": str(uuid4()), "text": "你好"}
        assert client.post(url, json=body).status_code == 401
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        assert client.post(url, json=body).status_code == 403
        headers = {"x-csrf-token": csrf}
        assert (
            client.post(url, json={**body, "text": "字" * 501}, headers=headers).status_code == 422
        )
        response = client.post(url, json=body, headers=headers)
        assert response.status_code == 200 and "graph" not in response.json()
        assert calls == [body]
