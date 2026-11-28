import struct
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup
from tests.test_voice_activity import pcm
from tests.test_voice_calls import Runner

STREAM = "8bdc7d72-2cd7-4872-aa69-e67ab88911f8"


def packet(sequence, data):
    return struct.pack(">4sII", b"VC02", sequence, 0) + data


def start_config(**values):
    return {"audio_protocol": 2, "audio_stream": STREAM, **values}


@pytest.mark.parametrize("kind", ["start", "resume"])
def test_socket_requires_session_origin_and_csrf(setup, kind):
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
                {"type": kind, "id": str(uuid4()), "instruct": "voice", "csrf": csrf + "x"}
            )
            assert ws.receive_json()["type"] == "error"
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_socket_pcm_to_real_controller_history_and_disconnect_resume(setup, monkeypatch):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    runner = Runner()
    app.state.service.voice_calls.factory = lambda _: runner
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json(start_config(type="start", id=str(uuid4()), instruct="voice", csrf=csrf))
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
                ws.send_bytes(packet(index // 2560, data[index : index + 2560]))
            types = []
            while True:
                event = ws.receive_json()
                types.append(event["type"])
                if event["type"] == "turn_end":
                    assert event["status"] == "completed"
                    break
            assert {"speech_start", "transcript", "text", "audio"} <= set(types)
            call = app.state.service.voice_calls.current
            detached = threading.Event()
            original_detach = call.detach

            def observe_detach(lease):
                original_detach(lease)
                detached.set()

            monkeypatch.setattr(call, "detach", observe_detach)
            # 显式断开并等服务端处理，避免context退出先取消ASGI清理任务。
            ws.close()
            assert detached.wait(3)
        call = app.state.service.voice_calls.current
        assert not runner.closed
        history = client.get("/api/jobs/" + job["id"]).json()
        assert history["voice_state"] == "paused" and history["chat_turns"][0]["user"] == "你好"
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json(start_config(type="resume", id=job["id"], csrf=csrf))
            while True:
                event = ws.receive_json()
                if event["type"] == "phase" and event["phase"] == "ready":
                    break
            assert app.state.service.voice_calls.current is call
            ws.send_json({"type": "end"})
            # TestClient退出context会取消ASGI任务，先确认end已被服务端接收。
            assert call.stop.wait(3)
        call.wait()
        assert runner.closed


def test_explicit_release_http_requires_auth_and_csrf(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    app.state.service.voice_calls.factory = lambda _: Runner()
    with TestClient(app) as client:
        url = f"/api/voice-calls/{uuid4()}/end"
        assert client.post(url).status_code == 401
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        call, lease = app.state.service.voice_calls.connect(
            {"type": "start", "id": str(uuid4()), "instruct": "女声"}
        )
        call.detach(lease)
        url = f"/api/voice-calls/{call.job_id}/end"
        assert client.post(url).status_code == 403
        assert not call.stop.is_set()
        response = client.post(url, headers={"x-csrf-token": csrf})
        assert response.status_code == 200
        assert response.json()["voice_state"] == "cold" and not call.thread.is_alive()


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
            ws.send_json(start_config(type="start", id=str(uuid4()), instruct="voice", csrf=csrf))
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


def test_socket_accepts_bunched_audio_without_wall_clock_dropping(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    app.state.service.voice_calls.factory = lambda _: Runner()
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json(start_config(type="start", id=str(uuid4()), instruct="voice", csrf=csrf))
            while True:
                event = ws.receive_json()
                if event["type"] == "phase" and event["phase"] == "ready":
                    break
            for index in range(168):
                ws.send_bytes(packet(index, bytes(2560)))
            while True:
                event = ws.receive_json()
                assert event["type"] not in {"error", "input_gap"}
                if event["type"] == "input_ack" and event["sequence"] == 167:
                    break
            assert event["samples"] == 168 * 1280
            call = app.state.service.voice_calls.current
            assert not call.stop.is_set()
            assert app.state.service.voice_calls.journal.size(call.job_id) == 168 * 2560
            ws.send_json({"type": "end"})
            assert call.stop.wait(3)


def test_socket_ramble_without_audio_starts_and_continues_after_played(setup):
    from tests.test_voice_ramble import RambleRunner

    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    runner = RambleRunner()
    app.state.service.voice_calls.factory = lambda _: runner
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json(
                start_config(
                    type="start",
                    id=str(uuid4()),
                    csrf=csrf,
                    instruct="自然女声",
                    conversation_mode="ramble",
                    topic="下雨天",
                    origin="development",
                )
            )
            while True:
                event = ws.receive_json()
                if event["type"] == "phase" and event["phase"] == "ready":
                    break
            ws.send_json({"type": "ramble_ready"})
            for index in range(2):
                while True:
                    event = ws.receive_json()
                    if event["type"] == "turn_end":
                        assert event["status"] == "completed"
                        break
                if index == 0:
                    ws.send_json({"type": "played", "turn_id": event["turn_id"], "samples": 4800})
            call = app.state.service.voice_calls.current
            job = client.get("/api/jobs/" + call.job_id).json()
            assert job["origin"] == "development" and job["conversation_mode"] == "ramble"
            assert len(job["chat_turns"]) == 2 and all(t["automatic"] for t in job["chat_turns"])
            assert app.state.service.voice_calls.journal.size(call.job_id) == 0
            ws.send_json({"type": "end"})
            assert call.stop.wait(3)
