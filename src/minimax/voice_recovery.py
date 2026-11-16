"""对话恢复与连接租约；模型可回收，对话记录保持原ID。"""

import queue
from uuid import uuid4

from minimax.avatar_chat import AvatarChat


class VoiceRecovery:
    def connect(self, payload):
        with self.transition:
            kind = payload.get("type")
            if kind == "resume":
                call = self.resume(payload)
            elif kind == "start":
                call = self.start(payload)
            else:
                raise ValueError("未知通话连接操作")
            return call, call.attach()

    def _resume_job(self, identifier):
        service = self.service
        with service.lock:
            job = service.get_job(identifier)
            if (
                job["workflow"] != "voice_chat"
                or job["hidden"]
                or job.get("delete_outputs_pending")
            ):
                raise ValueError("该对话已删除或正在清理，不能恢复")
            if len(job.get("chat_turns", [])) >= 60:
                raise ValueError("本对话已达60轮，请开始新对话")
            if job["status"] not in {"running", "paused", "completed", "failed"}:
                raise ValueError("当前对话不能恢复")
            for key in ("reference_id", "avatar_id"):
                if job.get(key):
                    row = service._file(job[key])
                    service.file_path(row["id"])
            if job.get("voice_mode") == "reference" and not job.get("reference_id"):
                raise ValueError("声音参考缺失，不能恢复")
            if job.get("image_agent") and not job.get("avatar_id"):
                raise ValueError("角色初始图缺失，不能恢复")
            return job

    def resume(self, payload):
        from minimax.voice_calls import VoiceCallConnection

        identifier = AvatarChat.identifier(payload.get("id"))
        with self.transition:
            if self.closed:
                raise ValueError("语音入口已关闭")
            self._resume_job(identifier)
            current = self.current
            if current and current.job_id == identifier and current.thread.is_alive():
                try:
                    current.alive()
                except InterruptedError:
                    current.end(preserve=True)
                    current.runner.close()
                    current.wait()
                else:
                    return current
            self.yield_for_task(lambda: self._resume_job(identifier))
            with self.service.lock:
                job = self._resume_job(identifier)
                if (
                    self.busy
                    or self.service.active_jobs()
                    or any(
                        controller.busy
                        for controller in (
                            self.service.avatar_chat,
                            self.service.live_avatar,
                            self.service.long_video,
                            self.service.lip_sync,
                        )
                    )
                ):
                    raise ValueError("GPU有其他任务或尚未释放，请稍后继续对话")
                if self.service._queue_job_ids(self.service.gateway.request("GET", "/queue")):
                    raise ValueError("ComfyUI有其他任务，请稍后继续对话")
                runner = (self.agent_factory if job.get("image_agent") else self.factory)(
                    self.service.config.repo_root
                )
                runner.require_ready()
                if not runner.text_source().available:
                    raise ValueError("请先配置服务端DeepSeek")
                self.service.lip_sync.release()
                for turn in job["chat_turns"]:
                    if turn["status"] == "running":
                        turn.update(status="interrupted", error="上次运行已中断，未重发问题")
                for task in job.get("image_tasks", []):
                    if task["status"] in {"preparing", "generating"}:
                        task.update(status="cancelled", error="上次运行已中断，未重新生成")
                job.update(
                    status="running",
                    voice_state="connected",
                    chat_phase="preparing",
                    model_phase="preparing",
                    error=None,
                    resume_count=job.get("resume_count", 0) + 1,
                )
                self.service._save(job)
                call = VoiceCallConnection(self.service, identifier, runner)
                self.current = call
                try:
                    call.thread.start()
                except RuntimeError:
                    job.update(status="failed", voice_state="cold", error="无法启动恢复的通话")
                    self.service._save(job)
                    runner.close()
                    raise
                return call

    def yield_for_task(self, validate):
        """只回收已脱离页面且没有图片计算的运行，等待时不持有service锁。"""
        with self.transition:
            call = self.current
            if call is None:
                return
            with call.lock:
                if call.attached or not call.thread.is_alive():
                    if call.cleanup_error:
                        raise RuntimeError("上次通话资源未确认释放，请先处理错误")
                    return
                if call.image_running():
                    raise ValueError("原对话的图片仍在生成，请等待完成或明确结束当前运行")
                validate()
                with self.service.lock:
                    job = call._job()
                    job["voice_state"] = "releasing"
                    self.service._save(job)
                call.end(preserve=True)
            call.runner.close()
            call.wait()
            if call.cleanup_error:
                raise RuntimeError("通话资源释放失败，新任务未启动")

    def end_session(self, identifier):
        identifier = AvatarChat.identifier(identifier)
        with self.transition:
            with self.service.lock:
                job = self.service.get_job(identifier)
                if job["workflow"] != "voice_chat" or job["hidden"]:
                    raise ValueError("找不到可结束的对话")
            call = self.current
            if call and call.job_id == identifier and call.thread.is_alive():
                call.end()
                call.runner.close()
                call.wait()
            return self.service.get_job(identifier)


class VoiceConnectionRecovery:
    def init_recovery(self):
        self.attached = True
        self.lease = self._job().get("connection_generation", 0)
        self.detached_at = None
        self.preserve_on_close = False
        self.cleanup_error = None

    def image_running(self):
        return bool(self.images and self.images.thread and self.images.thread.is_alive())

    def connected(self, lease):
        with self.lock:
            return self.attached and lease == self.lease

    def check_lease(self, lease):
        if lease is not None and not self.connected(lease):
            raise InterruptedError("连接已被新的恢复连接接管")

    def _interrupt_detached_turn(self):
        self.latest = str(uuid4())
        self.answer_epoch += 1
        self.pending = None
        if not self.reliable_input:
            self.vad.reset()
        job = self._job()
        if job["chat_turns"]:
            turn = job["chat_turns"][-1]
            if turn["status"] in {"running", "completed"} and not turn.get("heard_complete"):
                turn.update(status="interrupted", error="页面连接已断开，未播完回答已停止")
        return job

    def attach(self):
        with self.lock, self.service.lock:
            self.alive()
            job = self._interrupt_detached_turn()
            self.lease += 1
            self.attached = True
            self.detached_at = None
            self.preserve_on_close = False
            self.muted = False
            self.activity = self.service.config.monotonic()
            self.events = queue.Queue(maxsize=256)
            job.update(
                connection_generation=self.lease,
                voice_state="connected",
                chat_phase="ready" if self.ready else job.get("model_phase", "preparing"),
            )
            self.service._save(job)
            self._snapshot()
            self.push({"type": "phase", "phase": job["chat_phase"]})
            self.wake.set()
            return self.lease

    def detach(self, lease):
        with self.lock, self.service.lock:
            if not self.connected(lease) or self.stop.is_set():
                return
            job = self._interrupt_detached_turn()
            self.attached = False
            self.detached_at = self.service.config.monotonic()
            self.preserve_on_close = True
            self.events = queue.Queue(maxsize=256)
            job.update(voice_state="paused", chat_phase="paused")
            self.service._save(job)
            self.wake.set()

    def read_events(self, lease):
        with self.lock:
            self.check_lease(lease)
            events = []
            for _ in range(32):
                try:
                    events.append(self.events.get_nowait())
                except queue.Empty:
                    break
            return events
