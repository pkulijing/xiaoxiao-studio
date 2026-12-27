"""Local registration exercises real files and the public CLI without GPU or network."""

import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/register_audio_runtime.py"


@pytest.fixture
def installation(tmp_path):
    project, code = tmp_path / "project", tmp_path / "code"
    for name, env in [
        ("ming", "ComfyUI"),
        ("breeze", "audio-breeze"),
        ("voxcpm", "audio-voxcpm"),
        ("meanvc", "MeanVC2"),
    ]:
        python = project / "third_party" / env / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        worker = code / f"scripts/audio_{name}_worker.py"
        worker.parent.mkdir(parents=True, exist_ok=True)
        worker.write_text("# fixture worker\n")
    for name in ("ming3", "breeze2", "voxcpm2", "meanvc2"):
        (project / "models/audio" / name).mkdir(parents=True)
    bridge = code / "configs/comfy_nodes/minimax_audio/__init__.py"
    bridge.parent.mkdir(parents=True)
    bridge.write_text("# fixture bridge\n")
    results = code / "docs/17-fixture/assets/results"
    for name, model in (("ming3", "ming3"), ("meanvc2", "MeanVC2")):
        folder = results / name
        folder.mkdir(parents=True)
        with wave.open(str(folder / "smoke.wav"), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x10\x00" * 4000)
        (folder / "smoke.json").write_text(
            json.dumps({"model": model, "sample_rate": 16000, "seconds": 0.25})
        )
    return project, code, bridge


def invoke(project, code):
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--project-root", str(project), "--code-root", str(code)],
        env=environment,
        capture_output=True,
        text=True,
    )


def test_register_cli_writes_ready_flags_and_bridge_symlink(installation):
    project, code, bridge = installation
    result = invoke(project, code)
    assert result.returncode == 0, result.stderr
    runtime = project / "third_party/audio/runtime.json"
    data = json.loads(runtime.read_text())
    assert data["ming3"]["ready"] is True
    assert data["meanvc2"]["ready"] is True
    assert data["breeze2"]["ready"] is False
    assert data["voxcpm2"]["ready"] is False
    assert data["meanvc2"]["python"] == str(project / "third_party/MeanVC2/.venv/bin/python")
    link = project / "third_party/ComfyUI/custom_nodes/MinimaxLocalAudio/__init__.py"
    assert link.is_symlink() and link.samefile(bridge)
    assert invoke(project, code).returncode == 0


def test_register_accepts_actual_metadata_suffix(installation):
    project, code, _ = installation
    folder = code / "docs/17-fixture/assets/results/ming3"
    (folder / "smoke.json").rename(folder / "smoke.metadata.json")
    result = invoke(project, code)
    assert result.returncode == 0, result.stderr
    assert json.loads((project / "third_party/audio/runtime.json").read_text())["ming3"]["ready"]


def test_register_refuses_foreign_node_without_writing_runtime(installation):
    project, code, _ = installation
    node = project / "third_party/ComfyUI/custom_nodes/MinimaxLocalAudio/__init__.py"
    node.parent.mkdir(parents=True)
    node.write_text("foreign node")
    result = invoke(project, code)
    assert result.returncode != 0
    assert "Refusing to replace an unrelated node" in result.stderr
    assert node.read_text() == "foreign node"
    assert not (project / "third_party/audio/runtime.json").exists()


def test_register_refuses_foreign_runtime_without_overwriting(installation):
    project, code, _ = installation
    runtime = project / "third_party/audio/runtime.json"
    runtime.parent.mkdir(parents=True)
    runtime.write_text('{"unrelated_service": {"ready": true}}')
    result = invoke(project, code)
    assert result.returncode != 0
    assert "Refusing to replace unrelated runtime" in result.stderr
    assert runtime.read_text() == '{"unrelated_service": {"ready": true}}'
    assert not (project / "third_party/ComfyUI/custom_nodes/MinimaxLocalAudio").exists()


def test_registered_bridge_can_move_after_old_worktree_was_removed(installation):
    project, code, bridge = installation
    assert invoke(project, code).returncode == 0
    previous = bridge.with_name("deleted-previous.py")
    node = project / "third_party/ComfyUI/custom_nodes/MinimaxLocalAudio/__init__.py"
    node.unlink()
    node.symlink_to(previous)
    runtime = project / "third_party/audio/runtime.json"
    data = json.loads(runtime.read_text())
    data["_bridge_source"] = str(previous)
    runtime.write_text(json.dumps(data))
    result = invoke(project, code)
    assert result.returncode == 0, result.stderr
    assert node.samefile(bridge)


def test_register_does_not_trust_metadata_when_wav_is_silent(installation):
    project, code, _ = installation
    audio_path = code / "docs/17-fixture/assets/results/ming3/smoke.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x00" * 4000)
    assert invoke(project, code).returncode == 0
    runtime = json.loads((project / "third_party/audio/runtime.json").read_text())
    assert runtime["ming3"]["ready"] is False
