"""真实子进程验证语音 worker 的结果契约与整个进程组的退出。"""

import contextlib
import json
import os
import signal
import sys
import time
import wave
from pathlib import Path

import pytest

from minimax.audio_runtime import AudioRunner

WORKER_SOURCE = r"""
import array
import json
import math
import os
import signal
import subprocess
import sys
import time
import wave
from pathlib import Path

request = json.loads(Path(sys.argv[2]).read_text())
folder = Path(request["output"]).parent
(folder / "worker.pid").write_text(str(os.getpid()))
(folder / "environment.json").write_text(json.dumps(dict(os.environ)))
mode = request["test_mode"]
if mode == "missing":
    sys.exit(0)
if mode == "failed":
    print("STUB_FAILURE: model refused this input", flush=True)
    sys.exit(17)
if mode == "invalid":
    Path(request["output"]).write_bytes(b"not an audio file")
    sys.exit(0)
if mode in {"timeout", "interrupt"}:
    if mode == "timeout":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    subprocess.Popen([sys.executable, str(Path(__file__).with_name("child.py")), str(folder)])
    while True:
        time.sleep(0.05)
frames = {"heart_limit": 2881280, "tts_limit": 3600 * 16000, "tts_over": 3600 * 16000 + 3200, "tts_long": 301 * 16000}.get(mode, 8000)
cycle = array.array("h", (int(8000 * math.sin(2 * math.pi * 220 * n / 16000)) for n in range(16000)))
values = cycle * (frames // 16000) + cycle[:frames % 16000]
if mode == "silent":
    values = array.array("h", [0] * 8000)
if sys.byteorder != "little":
    values.byteswap()
with wave.open(request["output"], "wb") as handle:
    handle.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
    handle.writeframes(values.tobytes())
Path(request["metadata_output"]).write_text(json.dumps({"source": "test stub"}))
"""

CHILD_SOURCE = r"""
import os
import signal
import sys
import time
from pathlib import Path

signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path(sys.argv[1], "child.pid").write_text(str(os.getpid()))
while True:
    time.sleep(0.05)
"""


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    """每个测试定义完整输入环境，不读取宿主 HOME、配置或 Python 搜索路径。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(
        os,
        "environ",
        {
            "PATH": "/usr/bin:/bin",
            "HOME": str(home),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONPATH": "/comfyui/search/path/must/not/reach/worker",
        },
    )
    worker = tmp_path / "worker.py"
    worker.write_text(WORKER_SOURCE)
    (tmp_path / "child.py").write_text(CHILD_SOURCE)
    model_root = tmp_path / "model"
    model_root.mkdir()
    config = tmp_path / "runtime.json"
    config.write_text(
        json.dumps(
            {
                "stub": {
                    "ready": True,
                    "python": sys.executable,
                    "worker": str(worker),
                    "model_root": str(model_root),
                    "cwd": str(tmp_path),
                    "env": {
                        "AUDIO_RUNTIME_TEST": "explicit-config-value",
                        "PYTEST_CURRENT_TEST": "controlled-test-input",
                    },
                }
            }
        )
    )
    folder = tmp_path / "job"
    folder.mkdir()
    return AudioRunner(config), folder, home, model_root


def test_worker_success_requires_valid_wav_and_isolates_environment(runtime):
    runner, folder, home, model_root = runtime
    output = runner.run("stub", {"test_mode": "success", "text": "你好"}, folder, timeout=5)
    assert output == folder / "output.wav"
    with wave.open(str(output)) as handle:
        assert handle.getparams()[:4] == (1, 2, 16000, 8000)
        assert any(handle.readframes(8000))
    environment = json.loads((folder / "environment.json").read_text())
    assert "PYTHONPATH" not in environment
    assert environment["HOME"] == str(home)
    assert environment["AUDIO_RUNTIME_TEST"] == "explicit-config-value"
    assert environment["PATH"] == "/usr/bin:/bin"
    assert environment["PYTEST_CURRENT_TEST"] == "controlled-test-input"
    assert set(environment) == {
        "HOME",
        "PATH",
        "LANG",
        "LC_ALL",
        "AUDIO_RUNTIME_TEST",
        "PYTEST_CURRENT_TEST",
    }
    payload = json.loads((folder / "request.json").read_text())
    assert payload["model_root"] == str(model_root)
    assert payload["text"] == "你好"
    assert json.loads((folder / "metadata.json").read_text()) == {"source": "test stub"}
    assert not running(int((folder / "worker.pid").read_text()))


def test_zero_exit_without_output_is_not_success(runtime):
    runner, folder, _, _ = runtime
    with pytest.raises(RuntimeError, match="没有生成输出文件"):
        runner.run("stub", {"test_mode": "missing"}, folder, timeout=5)
    assert not (folder / "output.wav").exists()
    assert not running(int((folder / "worker.pid").read_text()))


def test_heart_codec_frame_padding_is_valid_at_180_second_limit(runtime):
    runner, folder, _, _ = runtime
    config = json.loads(runner.runtime.read_text())
    config["heartmula3"] = config["stub"]
    runner.runtime.write_text(json.dumps(config))
    output = runner.run("heartmula3", {"test_mode": "heart_limit"}, folder, timeout=10)
    with wave.open(str(output)) as handle:
        assert handle.getnframes() / handle.getframerate() == 180.08


@pytest.mark.parametrize("model", ["ming3", "breeze2", "voxcpm2"])
@pytest.mark.parametrize("mode", ["tts_limit", "tts_over", "tts_long"])
def test_tts_accepts_long_output_up_to_sixty_minutes(runtime, model, mode):
    runner, folder, _, _ = runtime
    config = json.loads(runner.runtime.read_text())
    config[model] = config["stub"]
    runner.runtime.write_text(json.dumps(config))
    if mode == "tts_over":
        with pytest.raises(ValueError, match="时长"):
            runner.run(model, {"test_mode": mode}, folder, timeout=20)
    else:
        output = runner.run(model, {"test_mode": mode}, folder, timeout=20)
        with wave.open(str(output)) as handle:
            assert handle.getnframes() / handle.getframerate() == (
                3600 if mode == "tts_limit" else 301
            )


def test_relative_job_directory_survives_worker_cwd_change(runtime, monkeypatch):
    runner, folder, _, _ = runtime
    monkeypatch.chdir(folder.parent)
    output = runner.run("stub", {"test_mode": "success"}, Path(folder.name), timeout=5)
    assert output == folder / "output.wav"


def test_failed_worker_surfaces_log_and_reaps_worker(runtime):
    runner, folder, _, _ = runtime
    with pytest.raises(RuntimeError, match="STUB_FAILURE: model refused this input"):
        runner.run("stub", {"test_mode": "failed"}, folder, timeout=5)
    assert not running(int((folder / "worker.pid").read_text()))


def test_zero_exit_with_corrupted_output_is_not_success(runtime):
    runner, folder, _, _ = runtime
    with pytest.raises(ValueError, match="音频无法读取"):
        runner.run("stub", {"test_mode": "invalid"}, folder, timeout=5)


def test_zero_exit_with_silent_output_is_not_success(runtime):
    runner, folder, _, _ = runtime
    with pytest.raises(ValueError, match="静音"):
        runner.run("stub", {"test_mode": "silent"}, folder, timeout=5)


def running(pid):
    """僵尸进程已无计算/GPU资源；孙进程由宿主 init 回收，不能假定马上消失。"""
    try:
        status = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return status.rsplit(")", 1)[1].split()[0] != "Z"


def assert_group_stopped(folder):
    parent = int((folder / "worker.pid").read_text())
    child = int((folder / "child.pid").read_text())
    deadline = time.monotonic() + 3
    while (running(parent) or running(child)) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not running(parent), f"worker {parent} 仍在运行"
    assert not running(child), f"子进程 {child} 仍在运行"
    assert not Path(f"/proc/{parent}").exists(), "AudioRunner 没有 wait 回收直接子进程"


def cleanup_group(folder):
    """测试失败时仍仅清理本次通过 PID 文件确认归属的进程组。"""
    marker = folder / "worker.pid"
    if marker.exists():
        with contextlib.suppress(ProcessLookupError):
            os.killpg(int(marker.read_text()), signal.SIGKILL)


def test_timeout_kills_term_resistant_worker_and_child_process_group(runtime):
    runner, folder, _, _ = runtime
    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError, match="语音处理超时"):
            runner.run("stub", {"test_mode": "timeout"}, folder, timeout=0.8)
        assert time.monotonic() - started < 7
        assert_group_stopped(folder)
    finally:
        cleanup_group(folder)


def test_interrupt_propagates_and_kills_child_that_ignores_term(runtime):
    runner, folder, _, _ = runtime

    class ProcessingInterrupted(BaseException):
        pass

    def interrupt():
        if (folder / "child.pid").exists():
            parent = int((folder / "worker.pid").read_text())
            child = int((folder / "child.pid").read_text())
            assert os.getpgid(parent) == parent
            assert os.getpgid(child) == parent
            raise ProcessingInterrupted("cancelled by ComfyUI")

    try:
        with pytest.raises(ProcessingInterrupted, match="cancelled by ComfyUI"):
            runner.run("stub", {"test_mode": "interrupt"}, folder, interrupt=interrupt, timeout=3)
        assert_group_stopped(folder)
    finally:
        cleanup_group(folder)


@pytest.mark.parametrize("source_seconds", [0.5, 1.0])
def test_conversion_runtime_checks_source_duration_contract(runtime, source_seconds):
    runner, folder, _, _ = runtime
    config = json.loads(runner.runtime.read_text())
    config["meanvc2"] = config["stub"]
    runner.runtime.write_text(json.dumps(config))
    for name, duration in (("source", source_seconds), ("reference", 0.5)):
        with wave.open(str(folder / (name + ".wav")), "wb") as handle:
            handle.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            handle.writeframes(b"\x10\x01" * int(duration * 16000))
    request = {
        "test_mode": "success",
        "source": str(folder / "source.wav"),
        "reference": str(folder / "reference.wav"),
    }
    if source_seconds == 0.5:
        assert runner.run("meanvc2", request, folder).exists()
    else:
        with pytest.raises(ValueError, match="时长"):
            runner.run("meanvc2", request, folder)


@pytest.mark.parametrize("key", ["PYTORCH_CUDA_ALLOC_CONF", "PYTORCH_ALLOC_CONF"])
def test_worker_does_not_inherit_host_cuda_allocator(runtime, monkeypatch, key):
    runner, folder, *_ = runtime
    monkeypatch.setenv(key, "backend:cudaMallocAsync")
    runner.run("stub", {"test_mode": "success"}, folder, timeout=5)
    environment = json.loads((folder / "environment.json").read_text())
    assert key not in environment


def test_worker_can_explicitly_configure_its_own_allocator(runtime, monkeypatch):
    runner, folder, *_ = runtime
    monkeypatch.setenv("PYTORCH_CUDA_ALLOC_CONF", "backend:cudaMallocAsync")
    config = json.loads(runner.runtime.read_text())
    config["stub"]["env"]["PYTORCH_CUDA_ALLOC_CONF"] = "backend:native"
    runner.runtime.write_text(json.dumps(config))
    runner.run("stub", {"test_mode": "success"}, folder, timeout=5)
    environment = json.loads((folder / "environment.json").read_text())
    assert environment["PYTORCH_CUDA_ALLOC_CONF"] == "backend:native"
