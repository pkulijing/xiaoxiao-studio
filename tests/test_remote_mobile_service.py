"""End-to-end integration tests: MobileService (remote mode) <-> GpuAgentServer."""

import json
import os
import socket
import threading
import time
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
import uvicorn
from fastapi.testclient import TestClient
from PIL import Image

from minimax.gpu_agent_server import GpuAgentConfig, create_gpu_agent_app
from minimax.mobile_app import create_app
from minimax.mobile_launcher import MobileLauncher
from minimax.mobile_service import MobileConfig, MobileService
from tests.test_gpu_agent_server import FakeGateway, FakeSoulxRunner, FakeTranscriber


def _tone_wav_bytes(seconds: float = 1.0, freq: float = 440.0, rate: int = 16000) -> bytes:
    import math
    import struct
    import wave

    frames = int(seconds * rate)
    samples = bytearray()
    for i in range(frames):
        val = int(16000 * math.sin(2 * math.pi * freq * i / rate))
        samples.extend(struct.pack("<h", val))
    buf = BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(samples)
    return buf.getvalue()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start_agent_server(app):
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started, "GPU Agent test server failed to start"
    return f"http://127.0.0.1:{port}", server, thread


def _png_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 64), (100, 150, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _login(client: TestClient, password: str = "test-pass-123") -> str:
    resp = client.post("/api/login", json={"password": password})
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


def test_remote_mode_end_to_end_image_and_realtime_gate(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    comfy_dir = tmp_path / "comfy"
    comfy_dir.mkdir(parents=True)
    gateway = FakeGateway(comfy_dir)
    agent_cfg = GpuAgentConfig(
        repo_root=repo_root,
        main_root=tmp_path / "agent-main",
        comfy_dir=comfy_dir,
        state_dir=tmp_path / "agent-state",
        token="agent-secret",
        label="HomePC 4090 Test",
    )
    agent_app = create_gpu_agent_app(
        agent_cfg,
        gateway=gateway,
        transcriber=FakeTranscriber(),
        poll=False,
    )
    agent_url, server, thread = _start_agent_server(agent_app)
    try:
        env_file = tmp_path / "nas" / ".env.local"
        env_file.parent.mkdir(parents=True)
        env_file.write_text("MOBILE_PASSWORD=test-pass-123\n", encoding="utf-8")

        mobile_cfg = MobileConfig(
            repo_root=repo_root,
            comfy_dir=tmp_path / "unused-comfy",
            data_dir=tmp_path / "nas",
            assets_dir=tmp_path / "nas" / "assets",
            env_file=env_file,
            password="test-pass-123",
            password_file=env_file,
            gpu_agent_url=agent_url,
            gpu_agent_token="agent-secret",
        )
        app = create_app(mobile_cfg, poll=False)
        service = app.state.service
        try:
            client = TestClient(app, base_url="http://127.0.0.1")
            csrf = _login(client)
            headers = {"X-CSRF-Token": csrf, "X-MiniMax-Origin": "development"}

            # Health & GPU endpoints reflect remote agent metadata.
            health = client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["mode"] == "remote"
            assert health.json()["comfy_available"] is True
            assert health.json()["agent_label"] == "HomePC 4090 Test"
            assert health.json()["realtime_available"] is False

            gpu = client.get("/api/gpu")
            assert gpu.status_code == 200
            assert gpu.json()["label"] == "HomePC 4090 Test"

            # LiveAvatar capabilities disabled with Step-2 notice.
            live_caps = client.get("/api/live-avatars/capabilities")
            assert live_caps.status_code == 200
            assert live_caps.json()["available"] is False
            assert "远程算力模式" in live_caps.json()["reason"]

            # Realtime submissions blocked cleanly.
            with pytest.raises(ValueError, match="远程算力模式"):
                service.live_avatar.submit({"id": str(uuid4()), "workflow": "live_avatar"})
            with pytest.raises(ValueError, match="远程算力模式"):
                service.avatar_chat.start({"id": str(uuid4()), "workflow": "avatar_chat"})
            with pytest.raises(ValueError, match="远程算力模式"):
                service.voice_calls.start({"id": str(uuid4()), "workflow": "voice_chat"})

            # Submit Z-Image job end-to-end through TaskQueue -> GpuAgentServer -> FakeGateway -> artifact pull.
            job_id = str(uuid4())
            submitted = client.post(
                "/api/jobs",
                json={
                    "id": job_id,
                    "workflow": "z_image",
                    "prompt": "a blue sky",
                    "aspect": "square",
                },
                headers=headers,
            )
            assert submitted.status_code == 200
            assert submitted.json()["status"] == "queued"

            service.refresh()
            job = client.get(f"/api/jobs/{job_id}").json()
            assert job["status"] == "completed"
            assert len(job["outputs"]) == 1
            assert job["origin"] == "development"

            file_id = job["outputs"][0]["id"]
            downloaded = client.get(f"/api/files/{file_id}")
            assert downloaded.status_code == 200
            assert downloaded.headers["content-type"] == "image/png"
            assert (tmp_path / "nas" / "assets" / "output" / job_id).is_dir()

            # Delete cleans NAS assets and remote agent record.
            deleted = client.delete(f"/api/jobs/{job_id}", headers=headers)
            assert deleted.status_code == 200
            assert deleted.json()["deleted"] is True
        finally:
            service.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_remote_mode_blob_dedupe_transcribe_gpu_release_and_soulx_queue(tmp_path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[1]
    comfy_dir = tmp_path / "comfy"
    comfy_dir.mkdir(parents=True)
    gateway = FakeGateway(comfy_dir)
    soulx = FakeSoulxRunner()
    monkeypatch.setattr(
        "minimax.gpu_agent_server.local_lip_sync_models",
        lambda _root, _gw: [
            {
                "id": "soulx",
                "label": "SoulX-FlashHead Pro",
                "available": True,
                "capabilities": {"max_seconds": 60, "prompt": False, "seed": False},
                "description": "test",
            },
            {
                "id": "h3",
                "label": "MiniMax H3",
                "available": False,
                "reason": "test",
                "capabilities": {"max_seconds": 20, "prompt": True, "seed": True},
                "description": "test",
            },
        ],
    )
    monkeypatch.setattr(
        "minimax.media_probe.MediaProbe.video",
        lambda _path, **_kw: (512, 512, 1.0),
    )

    agent_cfg = GpuAgentConfig(
        repo_root=repo_root,
        main_root=tmp_path / "agent-main",
        comfy_dir=comfy_dir,
        state_dir=tmp_path / "agent-state",
        token="agent-secret",
        label="HomePC 4090 Test",
    )
    agent_app = create_gpu_agent_app(
        agent_cfg,
        gateway=gateway,
        soulx_runner=soulx,
        transcriber=FakeTranscriber(),
        poll=False,
    )
    agent_url, server, thread = _start_agent_server(agent_app)
    try:
        env_file = tmp_path / "nas" / ".env.local"
        env_file.parent.mkdir(parents=True)
        env_file.write_text("MOBILE_PASSWORD=test-pass-123\n", encoding="utf-8")

        mobile_cfg = MobileConfig(
            repo_root=repo_root,
            comfy_dir=tmp_path / "unused-comfy",
            data_dir=tmp_path / "nas",
            assets_dir=tmp_path / "nas" / "assets",
            env_file=env_file,
            password="test-pass-123",
            password_file=env_file,
            gpu_agent_url=agent_url,
            gpu_agent_token="agent-secret",
        )
        app = create_app(mobile_cfg, poll=False)
        service = app.state.service
        try:
            client = TestClient(app, base_url="http://127.0.0.1")
            csrf = _login(client)
            headers = {"X-CSRF-Token": csrf, "X-MiniMax-Origin": "development"}

            # 1. Upload one image and reuse it across two i2i jobs; verify blob deduplication.
            up_img = client.post(
                "/api/files",
                files={"file": ("portrait.png", _png_bytes(), "image/png")},
                headers=headers,
            )
            assert up_img.status_code == 200
            img_id = up_img.json()["id"]

            for prompt in ("make it sunny", "make it snowy"):
                jid = str(uuid4())
                res = client.post(
                    "/api/jobs",
                    json={
                        "id": jid,
                        "workflow": "i2i",
                        "prompt": prompt,
                        "aspect": "square",
                        "target_id": img_id,
                    },
                    headers=headers,
                )
                assert res.status_code == 200, res.text
                assert res.json()["status"] == "queued"

            blobs_dir = tmp_path / "agent-state" / "blobs"
            blob_files = [
                p for p in blobs_dir.iterdir() if p.is_file() and not p.name.startswith(".")
            ]
            assert len(blob_files) == 1

            # Complete both i2i jobs so GPU is clear for subsequent checks.
            service.refresh()

            # 2. Remote reference audio transcription routed via blob upload.
            up_wav = client.post(
                "/api/files",
                files={"file": ("ref.wav", _tone_wav_bytes(), "audio/wav")},
                headers=headers,
            )
            assert up_wav.status_code == 200, up_wav.text
            audio_id = up_wav.json()["id"]
            tr = client.post(f"/api/files/{audio_id}/transcript", headers=headers)
            assert tr.status_code == 200, tr.text
            assert tr.json() == {"text": "你好世界"}

            # 3. Remote /api/gpu/release proxies cleanly to Agent and frees ComfyUI cache.
            gateway.cached_models = 1
            rel = client.post("/api/gpu/release", headers=headers)
            assert rel.status_code == 200, rel.text
            assert rel.json()["state"] == "idle"
            assert gateway.free_calls == 1

            # 4. TaskQueue keeps SoulX lip_sync waiting while remote ComfyUI is busy, then dispatches.
            gateway.queue_running = [[0, str(uuid4()), {}, {}, []]]
            lip_id = str(uuid4())
            lip_res = client.post(
                "/api/jobs",
                json={
                    "id": lip_id,
                    "workflow": "lip_sync",
                    "lip_sync_model": "soulx",
                    "target_id": img_id,
                    "reference_id": audio_id,
                },
                headers=headers,
            )
            assert lip_res.status_code == 200, lip_res.text
            assert lip_res.json()["status"] == "waiting"
            assert "等待" in (lip_res.json().get("waiting_reason") or "")
            assert soulx.calls == 0

            # Clear busy queue; refresh dispatches SoulX and completes once worker finishes.
            gateway.queue_running = []
            service.refresh()
            deadline = time.monotonic() + 5
            final = None
            while time.monotonic() < deadline:
                service.refresh()
                cur = client.get(f"/api/jobs/{lip_id}").json()
                if cur["status"] == "completed":
                    final = cur
                    break
                time.sleep(0.05)
            assert final is not None, client.get(f"/api/jobs/{lip_id}").json()
            assert soulx.calls == 1
            assert len(final["outputs"]) == 1
            assert final["outputs"][0]["media_type"] == "video/mp4"
        finally:
            service.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_mobile_launcher_supports_explicit_env_and_proxy_headers(tmp_path, monkeypatch):
    env_file = tmp_path / "nas-data" / ".env.local"
    monkeypatch.setenv("MINIMAX_ENV_FILE", str(env_file))
    monkeypatch.setenv("MINIMAX_DATA_DIR", str(tmp_path / "nas-data"))
    monkeypatch.setenv("MOBILE_HOST", "0.0.0.0")
    monkeypatch.setenv("MOBILE_ALLOWED_HOSTS", "nas.example.com,192.168.1.50")
    monkeypatch.setenv("MOBILE_PROXY_HEADERS", "1")
    monkeypatch.setenv("MOBILE_FORWARDED_ALLOW_IPS", "172.17.0.1")
    monkeypatch.setenv("GPU_AGENT_URL", "http://192.168.1.100:8190")
    monkeypatch.setenv("GPU_AGENT_TOKEN", "tok-123")
    monkeypatch.delenv("MOBILE_PASSWORD", raising=False)
    monkeypatch.delenv("MINIMAX_ASSETS_DIR", raising=False)

    launcher = MobileLauncher(tmp_path / "app", tmp_path / "app")
    launcher.initialize()
    assert env_file.is_file()
    assert oct(os.stat(env_file).st_mode & 0o777) == "0o600"

    config, host, port = launcher.configuration()
    assert host == "0.0.0.0"
    assert port == 8189
    assert config.data_dir == tmp_path / "nas-data"
    assert config.assets_dir == tmp_path / "nas-data" / "assets"
    assert config.env_file == env_file
    assert config.password_file == env_file
    assert config.proxy_headers is True
    assert config.forwarded_allow_ips == "172.17.0.1"
    assert "nas.example.com" in config.allowed_hosts

    # Missing token when GPU_AGENT_URL is set must fail fast.
    monkeypatch.setenv("GPU_AGENT_TOKEN", "")
    with pytest.raises(ValueError, match="GPU_AGENT_TOKEN"):
        launcher.configuration()


def test_allows_origin_for_proxy_tunnels_and_strict_local(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    env_file = tmp_path / "nas" / ".env.local"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("MOBILE_PASSWORD=test-pass-123\n", encoding="utf-8")

    proxy_cfg = MobileConfig(
        repo_root=repo_root,
        comfy_dir=tmp_path / "unused-comfy",
        data_dir=tmp_path / "nas",
        password="test-pass-123",
        allowed_hosts=(
            "localhost",
            "127.0.0.1",
            "[::1]",
            "192.168.31.196",
            "remote-access-8189.zconnect.cn",
        ),
        env_file=env_file,
        password_file=env_file,
        proxy_headers=True,
    )
    app = create_app(proxy_cfg, poll=False)
    service = app.state.service
    try:
        client = TestClient(app, base_url="http://192.168.31.196:8189")
        # ZSpace mobile app loopback tunnel with dynamic port + rewritten Host.
        res = client.post(
            "/api/login",
            json={"password": "test-pass-123"},
            headers={"Origin": "http://127.0.0.1:20120"},
        )
        assert res.status_code == 200, res.text
        csrf = res.json()["csrf_token"]

        # Subsequent mutating POST with CSRF + same dynamic-port Origin succeeds.
        res_logout = client.post(
            "/api/logout",
            headers={"Origin": "http://127.0.0.1:20120", "X-CSRF-Token": csrf},
        )
        assert res_logout.status_code == 200, res_logout.text

        # Remote-access domain Origin with rewritten LAN Host or matching Host succeeds.
        assert (
            client.post(
                "/api/login",
                json={"password": "test-pass-123"},
                headers={"Origin": "https://remote-access-8189.zconnect.cn"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/login",
                json={"password": "test-pass-123"},
                headers={
                    "Host": "remote-access-8189.zconnect.cn",
                    "Origin": "https://remote-access-8189.zconnect.cn",
                },
            ).status_code
            == 200
        )

        # Untrusted or opaque origins remain rejected.
        for bad_origin in ("https://evil.test", "null"):
            bad = client.post(
                "/api/login",
                json={"password": "test-pass-123"},
                headers={"Origin": bad_origin},
            )
            assert bad.status_code == 403, bad.text
            assert bad.json()["detail"] == "拒绝跨来源操作"
    finally:
        service.close()

    # Strict local mode (proxy_headers=False) still rejects mismatched port.
    local_cfg = MobileConfig(
        repo_root=repo_root,
        comfy_dir=tmp_path / "unused-comfy",
        data_dir=tmp_path / "local",
        password="test-pass-123",
        allowed_hosts=("127.0.0.1", "localhost", "[::1]"),
        proxy_headers=False,
    )
    local_app = create_app(local_cfg, poll=False)
    local_service = local_app.state.service
    try:
        client = TestClient(local_app, base_url="http://127.0.0.1:8189")
        rejected = client.post(
            "/api/login",
            json={"password": "test-pass-123"},
            headers={"Origin": "http://127.0.0.1:20120"},
        )
        assert rejected.status_code == 403, rejected.text
        assert rejected.json()["detail"] == "拒绝跨来源操作"
    finally:
        local_service.close()


def test_refresh_skips_prepared_scan_in_remote_mode_and_caches_in_local_mode(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]

    def _insert_prepared_job(service: MobileService, *, reclaimed: bool) -> str:
        jid = str(uuid4())
        body = {
            "id": jid,
            "workflow": "video_head_swap",
            "status": "completed",
            "prepared_video": f"minimax-mobile/{jid}/source.mp4",
            "prepared_reclaimed": reclaimed,
            "inputs": [],
            "outputs": [],
            "graph": {},
        }
        service.db.execute(
            "INSERT INTO jobs(id, body, status, hidden, delete_outputs_pending, origin) "
            "VALUES(?, ?, 'completed', 0, 0, 'user')",
            (jid, json.dumps(body, ensure_ascii=False)),
        )
        service.db.commit()
        return jid

    # Remote mode: never scans prepared_video/h3, not even once.
    remote_cfg = MobileConfig(
        repo_root=repo_root,
        comfy_dir=tmp_path / "unused-comfy",
        data_dir=tmp_path / "nas",
        assets_dir=tmp_path / "nas" / "assets",
        password="test-pass-123",
        gpu_agent_url="http://127.0.0.1:9",
        gpu_agent_token="tok",
    )
    remote = MobileService(remote_cfg)
    try:
        unreclaimed_id = _insert_prepared_job(remote, reclaimed=False)
        with patch.object(remote, "_load_prepared_cleanup_pending") as load_mock:
            remote.refresh()
            remote.refresh()
            load_mock.assert_not_called()
        assert remote._prepared_cleanup_pending is None
        assert not remote.get_job(unreclaimed_id)["prepared_reclaimed"]
    finally:
        remote.close()

    # Local mode: scans once, ignores already-reclaimed jobs on later ticks,
    # and still retries unreclaimed jobs until cleanup succeeds.
    local_cfg = MobileConfig(
        repo_root=repo_root,
        comfy_dir=tmp_path / "comfy",
        data_dir=tmp_path / "local",
        password="test-pass-123",
    )
    local = MobileService(local_cfg)
    try:
        reclaimed_id = _insert_prepared_job(local, reclaimed=True)
        pending_id = _insert_prepared_job(local, reclaimed=False)
        prepared_file = local_cfg.comfy_dir / "input" / "minimax-mobile" / pending_id / "source.mp4"
        prepared_file.parent.mkdir(parents=True, exist_ok=True)
        prepared_file.write_bytes(b"tmp-video")

        seen_calls = []
        orig_get_job = local.get_job

        def tracked_get_job(jid):
            seen_calls.append(jid)
            return orig_get_job(jid)

        with (
            patch.object(local, "get_job", side_effect=tracked_get_job),
            patch.object(
                local,
                "_load_prepared_cleanup_pending",
                wraps=local._load_prepared_cleanup_pending,
            ) as load_spy,
        ):
            local.refresh()
            assert load_spy.call_count == 1
            assert reclaimed_id not in seen_calls
            assert pending_id in seen_calls
            assert not prepared_file.exists()
            assert local._prepared_cleanup_pending == set()

            seen_calls.clear()
            local.refresh()
            assert load_spy.call_count == 1
            assert seen_calls == []
    finally:
        local.close()
