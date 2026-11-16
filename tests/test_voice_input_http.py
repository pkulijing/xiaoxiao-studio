import io
import struct
import wave
from uuid import uuid4

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup
from tests.test_voice_calls import Runner


def test_audio_confirmed_after_commit_and_reconnect_deduplicates(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    app.state.service.voice_calls.factory = lambda _: Runner()
    identifier, stream = str(uuid4()), str(uuid4())
    raw = b"\x01\x00" * 1280
    packet = struct.pack(">4sII", b"VC02", 0, 0) + raw
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        for kind in ["start", "resume"]:
            with client.websocket_connect(
                "/api/voice-calls/ws", headers={"origin": "http://testserver"}
            ) as ws:
                ws.send_json(
                    {
                        "type": kind,
                        "id": identifier,
                        "instruct": "女声",
                        "csrf": csrf,
                        "audio_protocol": 2,
                        "audio_stream": stream,
                    }
                )
                state = ws.receive_json()
                assert state["type"] == "input_state"
                assert state["sequence"] == (-1 if kind == "start" else 0)
                while True:
                    e = ws.receive_json()
                    if e["type"] == "phase" and e["phase"] == "ready":
                        break
                ws.send_bytes(packet)
                while True:
                    ack = ws.receive_json()
                    if ack["type"] == "input_ack":
                        break
                assert ack["sequence"] == 0 and ack["samples"] == 1280
                assert (
                    app.state.service.voice_calls.journal.state(identifier, stream)["sequence"] == 0
                )
        response = client.get(f"/api/voice-calls/{identifier}/recording.wav")
        assert response.status_code == 200
        with wave.open(io.BytesIO(response.content)) as wav:
            assert wav.getframerate() == 16000
            assert wav.readframes(wav.getnframes()) == raw
        result = client.post(f"/api/voice-calls/{identifier}/end", headers={"x-csrf-token": csrf})
        assert result.status_code == 200
        client.post("/api/jobs/delete", headers={"x-csrf-token": csrf}, json={"ids": [identifier]})


def test_legacy_protocol_is_explicitly_rejected(setup):
    config, gateway, _ = setup
    with TestClient(create_app(config, gateway, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as ws:
            ws.send_json({"type": "start", "id": str(uuid4()), "instruct": "女声", "csrf": csrf})
            event = ws.receive_json()
            assert event["type"] == "error" and "刷新" in event["message"]


def test_new_socket_fences_old_socket_with_explicit_notice(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    app.state.service.voice_calls.factory = lambda _: Runner()
    identifier, stream = str(uuid4()), str(uuid4())
    with TestClient(app) as client:
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        with client.websocket_connect(
            "/api/voice-calls/ws", headers={"origin": "http://testserver"}
        ) as old:
            old.send_json(
                {
                    "type": "start",
                    "id": identifier,
                    "instruct": "女声",
                    "csrf": csrf,
                    "audio_protocol": 2,
                    "audio_stream": stream,
                }
            )
            assert old.receive_json()["type"] == "input_state"
            with client.websocket_connect(
                "/api/voice-calls/ws", headers={"origin": "http://testserver"}
            ) as new:
                new.send_json(
                    {
                        "type": "resume",
                        "id": identifier,
                        "csrf": csrf,
                        "audio_protocol": 2,
                        "audio_stream": stream,
                    }
                )
                assert new.receive_json()["type"] == "input_state"
                while True:
                    event = old.receive_json()
                    if event["type"] == "error":
                        assert event["fatal"] and "接管" in event["message"]
                        break
                assert not app.state.service.voice_calls.current.stop.is_set()
                new.send_json({"type": "end"})
                assert app.state.service.voice_calls.current.stop.wait(3)
