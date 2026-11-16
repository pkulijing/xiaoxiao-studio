"""语音会话中的单图片任务；插话保留任务，挂断回收自有推理。"""

import json
import shutil
import threading
import time
from pathlib import Path
from uuid import uuid4

from PIL import Image

from minimax.voice_image_backend import VoiceImageBackend


class VoiceImages:
    def __init__(self, call):
        self.call = call
        self.folder = self.avatar = None
        self.backend = self.thread = None
        self.lock = threading.Lock()
        self.stopped = threading.Event()

    def prepare(self, folder, source):
        self.folder = Path(folder) / "images"
        self.folder.mkdir()
        self.avatar = self.folder / "avatar.png"
        with Image.open(source) as image:
            image.convert("RGB").save(self.avatar)

    def context(self):
        with self.call.service.lock:
            tasks = self.call._job().get("image_tasks", [])[-3:]
            return json.dumps(
                [{key: task[key] for key in ("id", "prompt", "status")} for task in tasks],
                ensure_ascii=False,
            )

    def submit(self, turn_id, prompt, check):
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 1500:
            raise ValueError("图片编辑指令须为1–1500字")
        with self.call.lock, self.call.service.lock:
            check()
            self._check()
            if self.call.latest != turn_id or not self.call.ready:
                raise InterruptedError("图片请求所属回答已停止")
            if self.thread and self.thread.is_alive():
                return {"status": "busy", "message": "上一张图片还在生成，请稍后再请求"}
            job = self.call._job()
            task = {
                "id": str(uuid4()),
                "turn_id": turn_id,
                "prompt": prompt.strip(),
                "status": "preparing",
                "file_id": None,
                "error": None,
            }
            job["image_tasks"].append(task)
            self.call.service._save(job)
            self.thread = threading.Thread(target=self._run, args=(task,), name="voice-image")
            try:
                self.thread.start()
            except RuntimeError:
                task.update(status="failed", error="无法启动图片任务")
                self.call.service._save(job)
                return {"status": "failed", "message": task["error"]}
            self.call._snapshot()
            return {
                "status": "queued",
                "task_id": task["id"],
                "message": "图片已受理，生成后网页自动显示，目前尚未完成",
            }

    def _check(self):
        if self.stopped.is_set():
            raise InterruptedError("图片任务已取消")
        self.call.alive()

    def _run(self, task):
        started = time.monotonic()
        status, error, path = "completed", None, None
        try:
            self._check()
            with self.lock:
                if self.stopped.is_set():
                    raise InterruptedError("图片任务已取消")
                if self.backend is None:
                    self.backend = VoiceImageBackend(
                        self.call.service.config.repo_root, self.folder, self.avatar
                    )
                backend = self.backend
            with self.call.lock, self.call.service.lock:
                job = self.call._job()
                current = next(t for t in job["image_tasks"] if t["id"] == task["id"])
                current["status"] = "generating"
                self.call.service._save(job)
                self.call._snapshot()
            path = backend.generate(task["id"], task["prompt"], self._check)
            self._check()
        except InterruptedError:
            status, error = "cancelled", "通话已结束，图片任务已取消"
        except Exception as exc:
            status, error = "failed", str(exc)[:500]
            with self.lock:
                backend, self.backend = self.backend, None
            if backend:
                backend.close()
        finally:
            with self.call.lock, self.call.service.lock:
                job = self.call._job()
                current = next(t for t in job["image_tasks"] if t["id"] == task["id"])
                if self.stopped.is_set() or self.call.stop.is_set() or job["hidden"]:
                    status, error = "cancelled", "通话已结束，图片任务已取消"
                if status == "completed":
                    try:
                        self._check()
                        relative = f"{self.call.job_id}/result_image_{task['id']}.png"
                        target = self.call.service._path({"kind": "output", "path": relative})
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(path, target)
                        file = self.call.service._output_file(job, relative)
                        current["file_id"] = file["id"]
                    except Exception as exc:
                        status, error = "failed", str(exc)[:500]
                current.update(
                    status=status, error=error, elapsed_seconds=time.monotonic() - started
                )
                self.call.service._save(job)
                if not job["hidden"] and not self.call.events.full():
                    self.call._snapshot()

    def stop(self):
        self.stopped.set()
        with self.lock:
            backend = self.backend
        if backend:
            backend.close()

    def wait(self, timeout=10):
        if self.thread and self.thread.ident is not None:
            self.thread.join(timeout)
            return not self.thread.is_alive()
        return True

    def close(self):
        self.stop()
        if not self.wait():
            raise RuntimeError("图片任务尚未退出，保留会话资源等待回收")
