"""单活动数字人聊天会话；模型跨轮驻留，轮次与结果持久化。"""

import math
import shutil
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from minimax.chat_avatar_runner import ChatAvatarRunner
from minimax.chat_history import ChatHistory, record_usage
from minimax.gpu_coordinator import gpu_operation
from minimax.llm_text import DEFAULT_CHAT_PERSONA


class AvatarChat:
    IDLE_SECONDS = 600
    SESSION_SECONDS = 1800
    MAX_TURNS = 30

    def __init__(self, service):
        self.service = service
        self._runner = None
        self.thread = None
        self.closed = False
        self.stop = threading.Event()
        self.cancel = threading.Event()
        self.wake = threading.Event()
        self.job_id = None
        for job in service.active_jobs():
            if job.get("workflow") == "avatar_chat":
                for turn in job["chat_turns"]:
                    if turn["status"] == "running":
                        turn.update(status="interrupted", error="网站重启，未重发请求")
                job.update(
                    status="failed",
                    chat_phase="interrupted",
                    error="网站已重启，对话已中断；历史和片段保留，请新建会话",
                )
                service._save(job)

    @property
    def runner(self):
        if self._runner is None:
            self._runner = ChatAvatarRunner(self.service.config.repo_root)
        return self._runner

    @property
    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def wait(self):
        if self.thread:
            self.thread.join(12)
            if self.thread.is_alive():
                raise RuntimeError("数字人对话尚未释放，保留数据库等待退出")

    def close(self):
        self.closed = True
        self.stop.set()
        self.wake.set()
        if self._runner:
            self._runner.close()
        self.wait()

    @staticmethod
    def identifier(value):
        try:
            if str(UUID(value)) == value:
                return value
        except (TypeError, ValueError, AttributeError):
            pass
        raise ValueError("会话或轮次ID无效")

    def job(self, job_id):
        job = self.service.get_job(job_id)
        if job["workflow"] != "avatar_chat" or job["hidden"]:
            raise ValueError("找不到可操作的数字人对话")
        return job

    @gpu_operation
    def start(self, payload):
        service = self.service
        if service.remote is not None:
            raise ValueError("当前为远程算力模式，数字人对话将在下一阶段接入")
        service.prepare_gpu_task({**payload, "workflow": "avatar_chat"})
        with service.lock:
            job_id = self.identifier(payload.get("id"))
            try:
                return self.job(job_id)
            except KeyError:
                pass
            instruct = payload.get("instruct")
            mode = payload.get("voice_mode") or (
                "reference" if payload.get("reference_id") else "description"
            )
            persona = payload.get("persona")
            if persona is None:
                persona = DEFAULT_CHAT_PERSONA
            if not isinstance(persona, str) or not 1 <= len(persona.strip()) <= 4000:
                raise ValueError("人物设定须为1–4000字")
            if mode not in {"description", "reference"}:
                raise ValueError("请选择参考音频或文字设计音色")
            if instruct is None and mode == "reference":
                instruct = ""
            if (
                not isinstance(instruct, str)
                or len(instruct.strip()) > 1000
                or (mode == "description" and not instruct.strip())
            ):
                raise ValueError("请填写1–1000字音色描述")
            reference, reference_text = None, payload.get("reference_text", "")
            if mode == "reference":
                reference = service._file(payload.get("reference_id"))
                if not reference["media_type"].startswith("audio/"):
                    raise ValueError("请选择音频作为声音参考")
                service.file_path(reference["id"])
                if reference.get("duration") is None or not 0.3 <= reference["duration"] <= 30:
                    raise ValueError("聊天参考音须为0.3–30秒，推荐5–30秒；较长素材请先制作参考音")
                if not isinstance(reference_text, str) or len(reference_text.strip()) > 1000:
                    raise ValueError("参考音文字不能超过1000字")
            if (
                self.closed
                or self.busy
                or service.active_jobs()
                or service.live_avatar.busy
                or service.long_video.busy
                or service.lip_sync.busy
            ):
                raise ValueError("已有生成任务或对话，请先完成或结束")
            if service._queue_job_ids(service.gateway.request("GET", "/queue")):
                raise ValueError("ComfyUI已有任务，请等待完成")
            picture = service._file(payload.get("target_id"))
            if (
                picture["media_type"] != "image/png"
                or min(picture["width"], picture["height"]) < 128
            ):
                raise ValueError("请选择至少128像素的清晰单人人像")
            image = service.file_path(picture["id"])
            # 旧 worker 已结束后才更换 runner；测试可注入同一可控实例。
            if self._runner is not None and getattr(self._runner, "closing", False):
                self._runner = None
            self.runner.require_ready()
            if not self.runner.text_source().available:
                raise ValueError("请先配置服务端DeepSeek地址、模型和密钥")
            self.stop.clear()
            self.cancel.clear()
            self.wake.clear()
            self.job_id = job_id
            self.started = self.last_activity = service.config.monotonic()
            job = {
                "id": job_id,
                "workflow": "avatar_chat",
                "status": "running",
                "prompt": "数字人对话",
                "instruct": instruct.strip(),
                "persona": persona.strip(),
                "voice_mode": mode,
                "reference_id": reference["id"] if reference else None,
                "reference_text": reference_text.strip() if reference else "",
                "target_id": picture["id"],
                "audio_model": "breeze2",
                "live_video_model": "soulx_lite",
                "seed": 42,
                "created_at": datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                "chat_phase": "preparing",
                "chat_turns": [],
                "error": None,
                "graph": {},
            }
            service.origins.insert_job(job)
            service.db.execute("INSERT INTO refs VALUES(?,?,?)", (job_id, picture["id"], "inputs"))
            if reference:
                service.db.execute(
                    "INSERT INTO refs VALUES(?,?,?)", (job_id, reference["id"], "inputs")
                )
            service.db.commit()
            self.thread = threading.Thread(
                target=self._run, args=(job_id, image), name="avatar-chat"
            )
            try:
                self.thread.start()
            except RuntimeError:
                job.update(status="failed", chat_phase="failed", error="无法启动对话")
                service._save(job)
                raise
            return self.job(job_id)

    def send(self, job_id, payload):
        with self.service.lock:
            job = self.job(job_id)
            turn_id = self.identifier(payload.get("id"))
            text = payload.get("text")
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500:
                raise ValueError("请填写1–500字问题")
            text = text.strip()
            for turn in job["chat_turns"]:
                if turn["id"] == turn_id:
                    if turn["user"] != text:
                        raise ValueError("相同轮次ID不能更换问题")
                    return job
            if (
                job_id != self.job_id
                or not self.busy
                or self.stop.is_set()
                or job["chat_phase"] != "ready"
                or job["status"] != "running"
            ):
                raise ValueError("对话尚未就绪或正在回答，请等待或打断当前回答")
            if len(job["chat_turns"]) >= self.MAX_TURNS:
                raise ValueError("本会话已达到30轮，请结束后新建")
            job["chat_turns"].append(
                {
                    "id": turn_id,
                    "user": text,
                    "reply": "",
                    "status": "running",
                    "chunks": [],
                    "error": None,
                }
            )
            job.update(chat_phase="replying", error=None)
            self.last_activity = self.service.config.monotonic()
            self.cancel.clear()
            self.service._save(job)
            self.wake.set()
            return job

    def interrupt(self, job_id, turn_id):
        with self.service.lock:
            job = self.job(job_id)
            if (
                job_id == self.job_id
                and job["chat_turns"]
                and job["chat_turns"][-1]["id"] == turn_id
                and job["chat_turns"][-1]["status"] == "running"
            ):
                self.cancel.set()
                job["chat_phase"] = "interrupting"
                self.service._save(job)
            return job

    def end(self, job_id):
        with self.service.lock:
            job = self.job(job_id)
            if job_id == self.job_id and job["status"] == "running":
                self.stop.set()
                self.wake.set()
                job["chat_phase"] = "ending"
                self.service._save(job)
            return job

    def _alive(self):
        with self.service.lock:
            job = self.service.get_job(self.job_id)
            if (
                self.closed
                or self.stop.is_set()
                or job["hidden"]
                or job["status"] != "running"
                or self.service.config.monotonic() - self.started >= self.SESSION_SECONDS
            ):
                raise InterruptedError("数字人会话已结束")

    def _run(self, job_id, image):
        service = self.service
        error = None
        try:
            with tempfile.TemporaryDirectory(prefix="minimax-chat-") as temporary:
                folder = Path(temporary)

                def phase(event):
                    self._alive()
                    with service.lock:
                        job = self.job(job_id)
                        if event["event"] == "voice_reference":
                            job["reference_input_sha256"] = event["input_sha256"]
                            job["prepared_reference_sha256"] = event["prepared_sha256"]
                            job["reference_seconds"] = event["seconds"]
                        else:
                            job["chat_phase"] = event["phase"]
                        service._save(job)

                native_job = self.job(job_id)
                if native_job.get("voice_mode") == "reference":
                    if not native_job["reference_text"].strip():
                        phase({"event": "phase", "phase": "transcribing_reference"})
                        transcript = service.transcript(native_job["reference_id"])["text"]
                        self._alive()
                        if not transcript.strip() or len(transcript) > 1000:
                            raise ValueError("参考音识别文字无效，请校正后重新创建会话")
                        with service.lock:
                            native_job = self.job(job_id)
                            native_job["reference_text"] = transcript.strip()
                            service._save(native_job)
                    with service.lock:
                        native_job = {
                            **self.job(job_id),
                            "_reference_path": str(service.file_path(native_job["reference_id"])),
                        }
                self.runner.prepare(native_job, image, folder, phase, self._alive)
                self._alive()
                with service.lock:
                    job = self.job(job_id)
                    job.update(
                        chat_phase="ready",
                        prepare_seconds=service.config.monotonic() - self.started,
                    )
                    self.last_activity = service.config.monotonic()
                    service._save(job)
                while True:
                    self._alive()
                    with service.lock:
                        job = self.job(job_id)
                        turn = job["chat_turns"][-1] if job["chat_turns"] else None
                        if not turn or turn["status"] != "running":
                            if service.config.monotonic() - self.last_activity >= self.IDLE_SECONDS:
                                self.stop.set()
                                break
                            turn = None
                        self.wake.clear()
                    if turn is None:
                        self.wake.wait(0.2)
                        continue
                    self._answer(job, turn, folder)
        except InterruptedError:
            pass
        except Exception as exc:
            error = str(exc)[:1000]
        finally:
            try:
                self.runner.close()
            except Exception as cleanup_error:
                service.gpu.fail("avatar", cleanup_error)
                error = "资源释放失败：" + str(cleanup_error)[:500]
            with service.lock:
                job = service.get_job(job_id)
                for turn in job["chat_turns"]:
                    if turn["status"] == "running":
                        turn.update(status="interrupted", error="会话已结束，未重发请求")
                # 已被另一服务启动标记中断时，不把它重新宣称为成功。
                if job["status"] in service.ACTIVE:
                    job.update(
                        status="failed" if error else "completed",
                        chat_phase="failed" if error else "ended",
                        error=error,
                    )
                    service._save(job)

    def _answer(self, job, turn, folder):
        service = self.service
        started = service.config.monotonic()

        def check():
            self._alive()
            if self.cancel.is_set():
                raise InterruptedError("回答已打断")

        def emit(event):
            if event["event"] == "llm_usage":
                with service.lock:
                    current = service.get_job(job["id"])
                    target = next(t for t in current["chat_turns"] if t["id"] == turn["id"])
                    record_usage(target, event["usage"])
                    service._save(current)
                return
            check()
            with service.lock:
                check()
                current = self.job(job["id"])
                target = current["chat_turns"][-1]
                if target["id"] != turn["id"]:
                    raise InterruptedError("旧轮次已失效")
                elapsed = service.config.monotonic() - started
                if event["event"] == "text":
                    target["reply"] += event["text"]
                    if len(target["reply"]) > 240:
                        raise ValueError("本轮回复超过240字限制")
                    target.setdefault("first_text_seconds", elapsed)
                elif event["event"] == "chunk":
                    source = Path(event["path"])
                    seconds = event["seconds"]
                    if (
                        source.is_symlink()
                        or not source.resolve().is_relative_to(folder.resolve())
                        or not source.is_file()
                        or not isinstance(seconds, (int, float))
                        or not math.isfinite(seconds)
                        or not 0 < seconds <= 0.961
                    ):
                        raise ValueError("对话片段路径或时钟无效")
                    index = len(target["chunks"])
                    relative = f"{job['id']}/turn_{turn['id']}_{index:04}.mp4"
                    destination = service._path({"kind": "output", "path": relative})
                    destination.parent.mkdir(mode=0o700, exist_ok=True)
                    shutil.copyfile(source, destination)
                    file = service.live_avatar.register(current, relative, seconds)
                    target["chunks"].append(
                        {"index": index, "file_id": file["id"], "seconds": seconds}
                    )
                    target.setdefault("first_chunk_seconds", elapsed)
                    source.unlink()
                service._save(current)

        status, error = "completed", None
        try:
            with service.lock:
                check()
                current = self.job(job["id"])
                current_turn = next(t for t in current["chat_turns"] if t["id"] == turn["id"])
                history = ChatHistory.from_root(service.config.repo_root).select(
                    current, current_turn
                )
                service._save(current)
            self.runner.answer(history, emit, check, self._alive)
            check()
            with service.lock:
                result = self.job(job["id"])["chat_turns"][-1]
                if not result["reply"].strip() or not result["chunks"]:
                    raise ValueError("本轮没有完整文字或可播放音画")
        except InterruptedError:
            status, error = "interrupted", "回答已打断，已生成片段保留"
        except Exception as exc:
            status, error = "failed", str(exc)[:1000]
        with service.lock:
            current = service.get_job(job["id"])
            current["chat_turns"][-1].update(
                status=status, error=error, elapsed_seconds=service.config.monotonic() - started
            )
            if current["status"] in service.ACTIVE:
                current["chat_phase"] = "ready"
            service._save(current)
            self.last_activity = service.config.monotonic()
        if any(getattr(worker, "closed", False) for worker in getattr(self.runner, "workers", [])):
            raise RuntimeError("本地模型进程已退出，请结束后新建会话")
