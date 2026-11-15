from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup
from tests.test_voice_activity import pcm
from tests.test_voice_calls import Runner


def test_socket_requires_session_origin_and_csrf(setup):
    config, gateway, _ = setup
    with TestClient(create_app(config, gateway, poll=False)) as client:
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                "/api/voice-calls/ws", headers={"origin": "http://testserver"}
            ),
        ):
            pass
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/api/voice-calls/ws", headers={"origin": "http://evil.test"}),
        ):
            pass
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json(
                {"type": "start", "id": str(uuid4()), "instruct": "voice", "csrf": csrf + "x"}
            )
            assert ws.receive_json()["type"] == "error"
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_socket_pcm_to_real_controller_history_and_disconnect_cleanup(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    runner = Runner()
    app.state.service.voice_calls.factory = lambda _: runner
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json({"type": "start", "id": str(uuid4()), "instruct": "voice", "csrf": csrf})
            job = None
            while True:
                event = ws.receive_json()
                if event["type"] == "job":
                    job = event["job"]
                    assert "graph" not in job
                if event["type"] == "phase" and event["phase"] == "ready":
                    break
            data = pcm(0.4, 2000) + pcm(0.7)
            for index in range(0, len(data), 2560):
                ws.send_bytes(data[index : index + 2560])
            types = []
            while True:
                event = ws.receive_json()
                types.append(event["type"])
                if event["type"] == "turn_end":
                    assert event["status"] == "completed"
                    break
            assert {"speech_start", "transcript", "text", "audio"} <= set(types)
        app.state.service.voice_calls.current.wait()
        assert runner.closed
        history = client.get("/api/jobs/" + job["id"]).json()
        assert history["status"] == "completed" and history["chat_turns"][0]["user"] == "你好"


def test_socket_rejects_oversized_or_invalid_pcm_and_stops_call(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    runner = Runner()
    app.state.service.voice_calls.factory = lambda _: runner
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json({"type": "start", "id": str(uuid4()), "instruct": "voice", "csrf": csrf})
            while True:
                event = ws.receive_json()
                if event["type"] == "phase" and event["phase"] == "ready":
                    break
            ws.send_bytes(b"1")
            while True:
                event = ws.receive_json()
                if event["type"] == "error":
                    assert "PCM" in event["message"]
                    break
        app.state.service.voice_calls.current.wait()
        assert runner.closed
