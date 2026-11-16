from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup
from tests.test_voice_activity import pcm
from tests.test_voice_calls import Runner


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


def test_socket_pcm_to_real_controller_history_and_disconnect_resume(setup):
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
        call = app.state.service.voice_calls.current
        assert not runner.closed
        history = client.get("/api/jobs/" + job["id"]).json()
        assert history["voice_state"] == "paused" and history["chat_turns"][0]["user"] == "你好"
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json({"type": "resume", "id": job["id"], "csrf": csrf})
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


def test_socket_recovers_from_bunched_audio_but_rejects_unbounded_flood(setup):
    config, gateway, _ = setup
    now = [1000.0]
    config.monotonic = lambda: now[0]
    app = create_app(config, gateway, poll=False)
    app.state.service.voice_calls.factory = lambda _: Runner()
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
            # 三秒静音集中到达，超过正常两秒突发预算，但不是无限洪泛。
            for _ in range(38):
                ws.send_bytes(bytes(2560))
            while True:
                event = ws.receive_json()
                if event["type"] in {"input_gap", "error"}:
                    assert event["type"] == "input_gap"
                    break
            call = app.state.service.voice_calls.current
            assert not call.stop.is_set()
            # 文字回答作有序屏障，确认前面的突发音频已全部处理。
            ws.send_json({"type": "text", "id": str(uuid4()), "text": "测试连接"})
            while True:
                event = ws.receive_json()
                if event["type"] == "turn_end":
                    ws.send_json({"type": "played", "turn_id": event["turn_id"], "samples": 4800})
                    break
            # 等待补充预算，再经同一连接完成一次真实控制器回答。
            now[0] += 4
            ws.send_json({"type": "audio_gap"})
            data = pcm(0.4, 2000) + pcm(0.7)
            for offset in range(0, len(data), 2560):
                ws.send_bytes(data[offset : offset + 2560])
            while True:
                event = ws.receive_json()
                if event["type"] == "turn_end":
                    assert event["status"] == "completed"
                    break
                assert event["type"] != "error"
            for _ in range(130):
                ws.send_bytes(bytes(2560))
            while True:
                event = ws.receive_json()
                if event["type"] == "error":
                    assert event["fatal"]
                    break
            assert call.stop.wait(3)
