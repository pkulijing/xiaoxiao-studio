from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from minimax.voice_image_backend import VoiceImageBackend


@pytest.fixture
def backend(tmp_path, monkeypatch):
    image = tmp_path / "avatar.png"
    Image.new("RGB", (64, 64)).save(image)
    monkeypatch.setattr("minimax.voice_image_backend.main_checkout", lambda _: tmp_path)
    captured = {"signals": [], "requests": []}
    monkeypatch.setenv("LIVE_LLM_API_KEY", "fixture-private-key")

    def popen(argv, **kw):
        captured.update(argv=argv, options=kw)
        return SimpleNamespace(pid=1234567, poll=lambda: None, wait=lambda timeout: 0)

    monkeypatch.setattr("minimax.voice_image_backend.subprocess.Popen", popen)
    monkeypatch.setattr(
        "minimax.voice_image_backend.os.killpg", lambda *args: captured["signals"].append(args)
    )
    monkeypatch.setattr(
        "minimax.voice_image_backend.httpx.get",
        lambda *args, **kw: httpx.Response(
            200, request=httpx.Request("GET", args[0]), json={"system": {"argv": captured["argv"]}}
        ),
    )
    value = VoiceImageBackend(tmp_path, tmp_path / "work", image)
    original_client = httpx.Client

    def handle(request):
        import json

        captured["requests"].append(request)
        if request.url.path == "/prompt":
            payload = json.loads(request.content)
            captured["graph"] = payload["prompt"]
            captured["id"] = payload["prompt_id"]
            return httpx.Response(200, json={"prompt_id": payload["prompt_id"], "node_errors": {}})
        if request.url.path.startswith("/history/"):
            folder = value.folder / "output" / captured["id"]
            folder.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (64, 64), "blue").save(folder / "result.png")
            return httpx.Response(
                200,
                json={
                    captured["id"]: {
                        "status": {"status_str": "success", "completed": True},
                        "outputs": {
                            "save": {
                                "images": [
                                    {
                                        "type": "output",
                                        "subfolder": captured["id"],
                                        "filename": "result.png",
                                    }
                                ]
                            }
                        },
                    }
                },
            )
        if request.url.path == "/interrupt":
            return httpx.Response(200, json={})
        raise AssertionError(request.url.path)

    monkeypatch.setattr(
        "minimax.voice_image_backend.httpx.Client",
        lambda **kw: original_client(**kw, transport=httpx.MockTransport(handle)),
    )
    yield value, captured
    value.close()


def test_native_backend_entry_uses_fixed_workflow_and_owned_process(backend):
    value, captured = backend
    path = value.generate("task-1", "blue sweater", lambda: None)
    assert path == value.folder / "output/task-1/result.png"
    assert captured["graph"]["sample"]["inputs"]["steps"] == 4
    args = captured["argv"]
    assert args[args.index("--reserve-vram") + 1] == "12"
    assert args[args.index("--user-directory") + 1] == str(value.folder / "user")
    assert "--disable-all-custom-nodes" in args
    assert "LIVE_LLM_API_KEY" not in captured["options"]["env"]
    value.close()
    value.close()
    assert len(captured["signals"]) == 1


def test_closed_backend_never_starts_a_process(backend):
    value, captured = backend
    value.close()
    with pytest.raises(InterruptedError):
        value.generate("task-1", "blue sweater", lambda: None)
    assert "argv" not in captured


def test_failed_close_can_retry_owned_image_process(backend, monkeypatch):
    import subprocess

    value, _ = backend
    calls = []
    process = SimpleNamespace(pid=1234567, returncode=None)

    def wait(timeout):
        calls.append(timeout)
        if len(calls) <= 2:
            raise subprocess.TimeoutExpired("fixture", timeout)
        process.returncode = 0
        return 0

    process.wait, process.poll = wait, lambda: process.returncode
    value.process = process
    with pytest.raises(subprocess.TimeoutExpired):
        value.close()
    value.close()
    assert process.poll() == 0
