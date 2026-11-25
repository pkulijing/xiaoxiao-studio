"""按需运行带原生显存预留的ComfyUI；仅管理本会话自有进程。"""

import os
import shutil
import signal
import socket
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path

import httpx
from PIL import Image

from minimax.mobile_workflows import MobileWorkflows
from minimax.repo_paths import main_checkout


class VoiceImageBackend:
    def __init__(self, repo, folder, image):
        self.repo, self.folder, self.image = Path(repo), Path(folder), Path(image)
        self.root = main_checkout(repo)
        self.lock = threading.Lock()
        self.closed = False
        self.process = self.log = None
        self.url = None

    def _check(self, check):
        check()
        if self.closed:
            raise InterruptedError("图片工具已停止")

    def _start(self, check):
        self._check(check)
        if self.process is not None:
            if self.process.poll() is not None:
                raise ValueError("图片推理进程已退出，请重新开始通话")
            return
        for name in ("input", "output", "temp", "user"):
            (self.folder / name).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.image, self.folder / "input/avatar.png")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        app = self.root / "third_party/ComfyUI"
        argv = [
            str(app / ".venv/bin/python"),
            str(app / "main.py"),
            "--listen",
            "127.0.0.1",
            "--port",
            str(port),
            "--extra-model-paths-config",
            str(self.repo / "configs/extra_model_paths.yaml"),
            "--reserve-vram",
            "12",
            "--disable-all-custom-nodes",
            "--offline",
            "--disable-assets",
        ]
        for name in ("input", "output", "temp", "user"):
            argv.extend([f"--{name}-directory", str(self.folder / name)])
        env = os.environ.copy()
        for key in ("PYTHONPATH", "LIVE_LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY"):
            env.pop(key, None)
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        with self.lock:
            if self.closed:
                raise InterruptedError("图片工具已停止")
            self.log = (self.folder / "comfy.log").open("ab")
            try:
                self.process = subprocess.Popen(
                    argv,
                    cwd=app,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=self.log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except BaseException:
                self.log.close()
                raise
            self.url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            self._check(check)
            if self.process.poll() is not None:
                raise ValueError("图片推理服务启动失败，请检查模型环境")
            try:
                response = httpx.get(self.url + "/system_stats", timeout=2, trust_env=False)
                response.raise_for_status()
                if str(self.folder / "user") not in response.json().get("system", {}).get(
                    "argv", []
                ):
                    raise ValueError("图片工具端口被其他服务占用")
                return
            except httpx.TransportError:
                time.sleep(0.2)
        raise TimeoutError("图片工具启动超过60秒")

    def generate(self, task_id, prompt, check):
        self._start(check)
        with Image.open(self.folder / "input/avatar.png") as image:
            size = image.size
        graph = MobileWorkflows(self.repo).build(
            "i2i", prompt=prompt, target="avatar.png", target_size=size, prefix=f"{task_id}/result"
        )
        with httpx.Client(base_url=self.url, timeout=5, trust_env=False) as client:
            self._check(check)
            response = client.post(
                "/prompt", json={"prompt": graph, "prompt_id": task_id, "client_id": task_id}
            )
            response.raise_for_status()
            submitted = response.json()
            if submitted.get("node_errors") or submitted.get("prompt_id") != task_id:
                raise ValueError("图片工作流未被正确受理，没有自动重发")
            deadline = time.monotonic() + 180
            try:
                while time.monotonic() < deadline:
                    self._check(check)
                    response = client.get("/history/" + task_id)
                    response.raise_for_status()
                    record = response.json().get(task_id)
                    if record:
                        status = record.get("status", {})
                        if status.get("status_str") != "success" or not status.get("completed"):
                            raise ValueError("图片生成失败，请稍后重试")
                        images = record.get("outputs", {}).get("save", {}).get("images", [])
                        if len(images) != 1 or images[0].get("type") != "output":
                            raise ValueError("图片任务没有返回单张有效结果")
                        relative = Path(images[0].get("subfolder", "")) / images[0]["filename"]
                        base = self.folder / "output"
                        path = base / relative
                        if (
                            relative.is_absolute()
                            or ".." in relative.parts
                            or not path.resolve().is_relative_to(base.resolve())
                            or any(p.is_symlink() for p in (path, *path.parents))
                        ):
                            raise ValueError("图片结果路径无效")
                        with Image.open(path) as image:
                            image.verify()
                        self._check(check)
                        return path
                    time.sleep(0.25)
                raise TimeoutError("图片生成超过180秒")
            except BaseException:
                with suppress(Exception):
                    client.post("/interrupt", json={"prompt_id": task_id})
                raise

    def close(self):
        with self.lock:
            if self.closed and (self.process is None or self.process.poll() is not None):
                return
            self.closed = True
            if self.process is not None:
                with suppress(ProcessLookupError):
                    os.killpg(self.process.pid, signal.SIGTERM)
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        os.killpg(self.process.pid, signal.SIGKILL)
                    self.process.wait(timeout=3)
                self.process = None
            if self.log:
                self.log.close()
