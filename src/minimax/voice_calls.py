"""单连接语音通话：持续收音、自动轮次、可取消回答与可听上下文。"""

import base64
import queue
import sqlite3
import tempfile
import threading
import wave
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from minimax.avatar_chat import AvatarChat
from minimax.chat_history import ChatHistory, record_usage
from minimax.gpu_coordinator import gpu_operation
from minimax.llm_text import DEFAULT_CHAT_PERSONA
from minimax.voice_activity import VoiceActivity
from minimax.voice_input_journal import VoiceInputJournal
from minimax.voice_ramble import VoiceRamble
from minimax.voice_recognition import VoiceRecognition
from minimax.voice_recovery import VoiceConnectionRecovery, VoiceRecovery


class VoiceCalls(VoiceRecovery):
    def __init__(self, service, *, runner_factory=None):
        self.service = service
        self.journal = VoiceInputJournal(service)
        from minimax.voice_agent_runner import VoiceAgentRunner
        from minimax.voice_call_runner import VoiceCallRunner

        if runner_factory is None:
            runner_factory = VoiceCallRunner
        self.factory = runner_factory
        self.agent_factory = (
            VoiceAgentRunner if runner_factory is VoiceCallRunner else runner_factory
        )
        self.current = None
        self.closed = False
        self.transition = threading.RLock()
        for job in service.active_jobs():
            if job.get("workflow") == "voice_chat":
                for turn in job["chat_turns"]:
                    if turn["status"] == "running":
                        turn.update(status="interrupted", error="服务重启，未重发问题")
                for task in job.get("image_tasks", []):
                    if task["status"] in {"preparing", "generating"}:
                        task.update(status="cancelled", error="服务重启，未重发图片任务")
                job.update(
                    status="failed",
                    voice_state="cold",
                    chat_phase="interrupted",
                    error="服务重启，可从历史继续对话",
                )
                service._save(job)

    @property
    def busy(self):
        return bool(self.current and (self.current.thread.is_alive() or self.current.cleanup_error))

    @gpu_operation
    def start(self, payload):
        if self.service.remote is not None:
            raise ValueError("当前为远程算力模式，实时语音通话将在下一阶段接入")
        with self.transition:
            self.service.prepare_gpu_task({**payload, "workflow": "voice_chat"})
            return self._start(payload)

    def _start(self, payload):
        from minimax.speech_delivery import speech_format

        audio_format = speech_format(payload.get("audio_format", "wav"))
        service = self.service
        with service.lock:
            if (
                self.closed
                or self.busy
                or service.active_jobs()
                or any(
                    controller.busy
                    for controller in (
                        service.avatar_chat,
                        service.live_avatar,
                        service.long_video,
                        service.lip_sync,
                    )
                )
            ):
                raise ValueError("已有生成任务或通话，请先完成或结束")
            identifier = AvatarChat.identifier(payload.get("id"))
            if service.db.execute("SELECT 1 FROM jobs WHERE id=?", (identifier,)).fetchone():
                raise ValueError("通话编号已使用，请重新开始")
            conversation_mode = payload.get("conversation_mode", "dialogue")
            topic = payload.get("topic", "")
            if not isinstance(conversation_mode, str) or conversation_mode not in {
                "dialogue",
                "ramble",
            }:
                raise ValueError("通话模式无效")
            ramble = conversation_mode == "ramble"
            if ramble and (not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 500):
                raise ValueError("碎碎念主题须为1–500字")
            persona = payload.get("persona", DEFAULT_CHAT_PERSONA)
            instruct = payload.get("instruct", "")
            mode = payload.get("voice_mode", "description")
            if not isinstance(persona, str) or not 1 <= len(persona.strip()) <= 4000:
                raise ValueError("人物设定须为1–4000字")
            if (
                not isinstance(mode, str)
                or mode not in {"reference", "description"}
                or not isinstance(instruct, str)
                or len(instruct) > 1000
            ):
                raise ValueError("声音配置无效")
            if mode == "description" and not instruct.strip():
                raise ValueError("请填写音色描述")
            reference, text = None, payload.get("reference_text", "")
            agent = payload.get("image_agent", False)
            if type(agent) is not bool:
                raise ValueError("图片Agent模式无效")
            if ramble and agent:
                raise ValueError("碎碎念模式不支持图片Agent")
            avatar = None
            if agent:
                avatar = service._file(AvatarChat.identifier(payload.get("avatar_id")))
                service.file_path(avatar["id"])
                if avatar["media_type"] != "image/png":
                    raise ValueError("请选择角色初始图片")
            if mode == "reference":
                reference = service._file(AvatarChat.identifier(payload.get("reference_id")))
                service.file_path(reference["id"])
                if (
                    not reference["media_type"].startswith("audio/")
                    or not reference.get("duration")
                    or not 0.3 <= reference["duration"] <= 30
                ):
                    raise ValueError("请选择0.3–30秒参考音")
                if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000:
                    raise ValueError("请先识别或填写准确参考文字")
            if service._queue_job_ids(service.gateway.request("GET", "/queue")):
                raise ValueError("ComfyUI已有任务，请等待完成")
            runner = (self.agent_factory if agent else self.factory)(service.config.repo_root)
            runner.require_ready(ramble=True) if ramble else runner.require_ready()
            if not runner.text_source().available:
                raise ValueError("请先配置服务端DeepSeek")
            job = {
                "id": identifier,
                "workflow": "voice_chat",
                "prompt": ("碎碎念：" + topic.strip())
                if ramble
                else ("语音图片Agent" if agent else "语音通话"),
                "conversation_mode": conversation_mode,
                "topic": topic.strip() if ramble else "",
                "ramble_paused": False,
                "image_agent": agent,
                "avatar_id": avatar["id"] if avatar else None,
                "image_tasks": [],
                "status": "running",
                "voice_state": "connected",
                "chat_phase": "preparing",
                "chat_turns": [],
                "persona": persona.strip(),
                "instruct": instruct.strip(),
                "voice_mode": mode,
                "reference_id": reference["id"] if reference else None,
                "reference_text": text.strip() if reference else "",
                "audio_model": "breeze2",
                "audio_format": audio_format,
                "created_at": datetime.fromtimestamp(service.config.clock(), UTC).isoformat(),
                "error": None,
                "graph": {},
            }
            service.origins.insert_job(job)
            if reference:
                service.db.execute(
                    "INSERT INTO refs VALUES(?,?,?)", (identifier, reference["id"], "inputs")
                )
            if avatar:
                service.db.execute(
                    "INSERT INTO refs VALUES(?,?,?)", (identifier, avatar["id"], "inputs")
                )
            service.db.commit()
            call = VoiceCallConnection(service, identifier, runner)
            self.current = call
            try:
                call.thread.start()
            except RuntimeError:
                job.update(status="failed", chat_phase="failed", error="无法启动通话")
                service._save(job)
                runner.close()
                raise
            return call

    def close(self):
        with self.transition:
            self.closed = True
            if self.current:
                self.current.end(preserve=True)
                self.current.runner.close()
                self.current.wait()


class VoiceCallConnection(VoiceRamble, VoiceConnectionRecovery):
    MAX_TURNS = 60

    def __init__(self, service, job_id, runner):
        self.service, self.job_id, self.runner = service, job_id, runner
        self.lock = threading.RLock()
        self.events = queue.Queue(maxsize=256)
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.vad = VoiceActivity(segment_long=True)
        self.recognition = VoiceRecognition(self)
        self.input_turn = None
        self.input_kind = None
        self.reliable_input = False
        self.audio_stream = None
        self.answer_epoch = 0
        self.background_error = None
        self.ready = False
        self.muted = False
        self.latest = None
        self.pending = None
        self.processing = False
        self.started = self.activity = service.config.monotonic()
        self.thread = threading.Thread(target=self._run, name="voice-call")
        self.images = None
        if service.get_job(job_id).get("image_agent"):
            from minimax.voice_images import VoiceImages

            self.images = VoiceImages(self)
        self.init_recovery()
        self.init_ramble()

    def push(self, event):
        with self.lock:
            if not self.attached:
                return
            try:
                self.events.put_nowait(event)
            except queue.Full as exc:
                self.stop.set()
                self.wake.set()
                raise ValueError("播放连接过慢，通话已停止，可从历史继续") from exc

    def _job(self):
        return self.service.get_job(self.job_id)

    def _snapshot(self):
        job = self._job()
        self.push(
            {"type": "job", "job": {key: value for key, value in job.items() if key != "graph"}}
        )

    def phase(self, phase, turn_id=None):
        with self.lock, self.service.lock:
            job = self._job()
            job["model_phase"] = phase
            job["chat_phase"] = phase if self.attached else "paused"
            self.service._save(job)
            self.push(
                {"type": "phase", "phase": phase, **({"turn_id": turn_id} if turn_id else {})}
            )

    def alive(self):
        with self.lock, self.service.lock:
            job = self._job()
            now = self.service.config.monotonic()
            if (
                self.stop.is_set()
                or job["hidden"]
                or now - self.started >= 1800
                or now - self.activity >= 600
            ):
                raise InterruptedError("通话已结束")

    def _begin(self, identifier=None):
        self.latest = identifier or str(uuid4())
        self.input_turn = self.latest
        self.input_kind = "text" if identifier is not None else "voice"
        self.answer_epoch += 1
        self.pending = None
        self.activity = self.service.config.monotonic()
        with self.service.lock:
            job = self._job()
            if job["chat_turns"]:
                last = job["chat_turns"][-1]
                if last["status"] in {"running", "completed"} and not last.get("heard_complete"):
                    last.update(status="interrupted", error="用户开口，未播完回答已停止")
                    self.service._save(job)
        self.push({"type": "speech_start", "turn_id": self.latest})
        self.wake.set()

    def feed(self, pcm, *, lease=None, captured=False, captured_interrupting=None):
        with self.lock:
            self.check_lease(lease)
            self.alive()
            if self.ramble:
                raise ValueError("碎碎念模式不接收麦克风输入")
            if not self.ready:
                return
            if not isinstance(pcm, bytes) or len(pcm) % 2 or len(pcm) > 65536:
                raise ValueError("音频须为有界PCM16块")
            if self.muted and not captured:
                return
            with self.service.lock:
                turns = self._job()["chat_turns"]
                last = turns[-1] if turns else None
                # 生成完成不等于播放完成；保留保护直到浏览器确认已听完。
                interrupting = self.processing or bool(
                    last
                    and (
                        last["status"] == "running"
                        or (
                            last["status"] == "completed"
                            and last.get("generated_samples", 0) > last.get("played_samples", 0)
                        )
                    )
                )
            if captured_interrupting is not None:
                interrupting = captured_interrupting
            for event in self.vad.feed(pcm, interrupting=interrupting):
                if event["type"] == "speech_start":
                    self._begin()
                elif event["type"] == "utterance":
                    self.recognition.submit(
                        self.input_turn, event["pcm"], final=event.get("final", True)
                    )
                elif event["type"] == "segment_end":
                    self.recognition.submit(self.input_turn, None, "", final=True)
                elif event["type"] in {"too_long", "discard"}:
                    self.push(
                        {
                            "type": "error",
                            "turn_id": self.latest,
                            "message": "请把话语控制在20秒内再说一次"
                            if event["type"] == "too_long"
                            else "话语太短，请再说一次",
                        }
                    )
                    self.phase("ready", self.latest)

    def configure_audio(self, stream, *, lease):
        with self.lock, self.service.lock:
            self.check_lease(lease)
            self.reliable_input = True
            if self.audio_stream != stream:
                self.finish_input()
                self.audio_stream = stream
            elif self.input_turn is not None and self.input_kind == "voice":
                self.latest = self.input_turn
                job = self._job()
                turn = next((t for t in job["chat_turns"] if t["id"] == self.input_turn), None)
                if (
                    turn
                    and turn["user"]
                    and not turn["reply"]
                    and not turn.get("generated_samples")
                ):
                    self.pending = (turn["id"], None, turn["user"])
                self.push(
                    {
                        "type": "input_focus",
                        "turn_id": self.input_turn,
                        "generating": self.pending is not None and not self.vad.started,
                    }
                )
            self.push(
                {"type": "input_progress", "recognition_seconds": self.recognition.bytes / 32000}
            )
            job = self._job()
            job["audio_protocol"] = 2
            job["audio_stream"] = stream
            self.service._save(job)
            self._snapshot()
            return self.service.voice_calls.journal.state(self.job_id, stream)

    def finish_input(self):
        for event in self.vad.finish():
            if event["type"] == "utterance":
                self.recognition.submit(self.input_turn, event["pcm"], final=True)
            elif event["type"] == "segment_end":
                self.recognition.submit(self.input_turn, None, "", final=True)

    def can_accept_audio(self):
        with self.lock:
            return (
                self.ready
                and self.recognition.bytes + len(self.vad.audio) + 2560
                <= self.recognition.MAX_BYTES
            )

    def accept_audio(self, stream, sequence, pcm, flags, *, lease):
        with self.lock:
            self.check_lease(lease)
            self.alive()
            if self.ramble:
                raise ValueError("碎碎念模式不接收麦克风输入")
            if stream != self.audio_stream:
                raise ValueError("录音流不一致，请刷新后继续")
            journal = self.service.voice_calls.journal
            added = journal.append(self.job_id, stream, sequence, pcm, flags)
            if added:
                if flags == 1:
                    self.finish_input()
                else:
                    self.feed(
                        pcm, lease=lease, captured=True, captured_interrupting=bool(flags & 2)
                    )
            state = journal.state(self.job_id, stream)
            return {"type": "input_ack", "stream": stream, **state}

    def control(self, value, *, lease=None):
        with self.lock:
            if value.get("type") == "end" and lease is not None and not self.connected(lease):
                return
            self.check_lease(lease)
            self.alive()
            kind = value.get("type")
            if kind in {"ramble_ready", "ramble_pause", "ramble_continue"}:
                self.ramble_control(kind, value.get("control_id"))
            elif kind == "mute":
                if type(value.get("muted")) is not bool:
                    raise ValueError("静音状态无效")
                self.muted = value["muted"]
                self.vad.reset()
            elif kind == "audio_gap":
                self.vad.reset()
                self.push({"type": "input_gap"})
            elif kind == "text":
                if self.ramble:
                    raise ValueError("碎碎念模式只需设置主题")
                text = value.get("text")
                identifier = AvatarChat.identifier(value.get("id"))
                if not self.ready or not isinstance(text, str) or not 1 <= len(text.strip()) <= 500:
                    raise ValueError("请在就绪后输入1–500字问题")
                with self.service.lock:
                    if any(t["id"] == identifier for t in self._job()["chat_turns"]):
                        raise ValueError("问题编号已使用，不重复提交")
                self.vad.reset()
                self._begin(identifier)
                self.recognition.submit(identifier, None, text.strip())
            elif kind == "played":
                samples = value.get("samples")
                if type(samples) is not int or samples < 0:
                    raise ValueError("播放进度无效")
                with self.service.lock:
                    job = self._job()
                    for turn in job["chat_turns"]:
                        if turn["id"] == value.get("turn_id"):
                            if samples > turn.get("generated_samples", 0):
                                raise ValueError("播放进度超过已生成音频")
                            turn["played_samples"] = max(samples, turn.get("played_samples", 0))
                            turn["heard_complete"] = (
                                turn["status"] == "completed"
                                and turn["played_samples"] == turn.get("generated_samples", 0)
                                and samples > 0
                            )
                            self.service._save(job)
                            self.wake.set()
                            break
            elif kind == "end":
                self.end()
            elif kind == "detach":
                self.detach(self.lease)
            else:
                raise ValueError("未知通话操作")

    def end(self, *, preserve=False, lease=None):
        with self.lock:
            if lease is not None and not self.connected(lease):
                return
            self.preserve_on_close = preserve
            self.stop.set()
            self.wake.set()
        if self.images:
            self.images.stop()

    def wait(self):
        if self.thread.ident is not None:
            self.thread.join(15)
            if self.thread.is_alive():
                raise RuntimeError("语音通话尚未释放，保留数据库等待退出")

    def _run(self):
        error = None
        temporary = tempfile.TemporaryDirectory(prefix="minimax-voice-")
        try:
            self._serve(Path(temporary.name))
        except InterruptedError:
            pass
        except Exception as exc:
            if not self.stop.is_set():
                error = str(exc)[:1000]
        finally:
            self.stop.set()
            self.recognition.wake.set()
            # 两类资源都尝试回收，任一失败会保留目录并阻止下一次GPU分配。
            for resource in (self.images, self.runner):
                if resource is not None:
                    try:
                        resource.close()
                    except Exception as exc:
                        self.cleanup_error = str(exc)[:1000]
            if self.recognition.thread.ident is not None:
                self.recognition.thread.join(15)
                if self.recognition.thread.is_alive():
                    self.cleanup_error = "语音识别线程尚未退出"
            error = error or self.background_error
            if self.cleanup_error is None:
                temporary.cleanup()
            else:
                self._retained_temporary = temporary
                error = "通话资源释放失败：" + self.cleanup_error
            with self.lock, self.service.lock:
                self.ready = False
                job = self._job()
                for turn in job["chat_turns"]:
                    if turn["status"] == "running":
                        turn.update(status="interrupted", error="通话已停止，未重发问题")
                job.update(
                    status="failed"
                    if error
                    else ("paused" if self.preserve_on_close else "completed"),
                    voice_state="cold",
                    input_samples=self.service.voice_calls.journal.size(self.job_id) // 2,
                    chat_phase="failed"
                    if error
                    else ("paused" if self.preserve_on_close else "ended"),
                    error=error,
                )
                self.service._save(job)
                if not self.events.full():
                    self._snapshot()
                if not self.events.full():
                    self.push({"type": "phase", "phase": job["chat_phase"]})

    def _serve(self, folder):
        with self.service.lock:
            job = self._job()
            if job["reference_id"]:
                job["_reference_path"] = str(self.service.file_path(job["reference_id"]))

        def prepare_event(event):
            self.alive()
            if event["event"] == "phase":
                self.phase(event["phase"])

        if self.images:
            self.images.prepare(folder, self.service.file_path(job["avatar_id"]))
        self.runner.prepare(job, folder, prepare_event, self.alive)
        if not self.ramble:
            self.recognition.thread.start()
        with self.lock, self.service.lock:
            self.alive()
            self.ready = True
            job = self._job()
            job["prepare_seconds"] = self.service.config.monotonic() - self.started
            self.service._save(job)
            self._snapshot()
            self.phase("ready")
        while True:
            self.alive()
            with self.lock:
                self.schedule_ramble()
                can_answer = (
                    self.attached
                    and not self.recognition.queue
                    and not self.recognition.active
                    and not self.vad.started
                )
                pending = self.pending if can_answer else None
                if can_answer:
                    self.pending = None
                self.processing = pending is not None
                self.wake.clear()
            if pending is None:
                self.wake.wait(0.1)
                continue
            try:
                self._answer(*pending)
            finally:
                with self.lock:
                    self.processing = False

    def _answer(self, identifier, pcm, text):
        with self.service.lock:
            known = next((t for t in self._job()["chat_turns"] if t["id"] == identifier), {})
            started = self.service.config.monotonic() - known.get("asr_seconds", 0)
        epoch = self.answer_epoch

        def check():
            self.alive()
            with self.lock:
                if self.latest != identifier or epoch != self.answer_epoch:
                    raise InterruptedError("回答已打断")

        audio = bytearray()
        turn = None
        diagnostic_failed = False
        status, error = "completed", None
        try:
            check()
            self.phase("transcribing" if pcm is not None else "thinking", identifier)
            if pcm is not None:
                text = self.runner.transcribe(pcm, check)
            check()
            if not text or not text.strip():
                raise ValueError("没有识别到有效短句，请再说一次")
            with self.lock, self.service.lock:
                check()
                job = self._job()
                turn = next((t for t in job["chat_turns"] if t["id"] == identifier), None)
                if turn is None:
                    raise ValueError("用户输入尚未保存")
                turn.update(status="running", error=None)
                history = ChatHistory.from_root(self.service.config.repo_root).select(
                    job,
                    turn,
                    voice=True,
                    image_context=self.images.context() if self.images else None,
                )
                self.service._save(job)
            self.phase("thinking", identifier)

            def emit(event):
                nonlocal diagnostic_failed
                with self.lock, self.service.lock:
                    job = self._job()
                    current = next(t for t in job["chat_turns"] if t["id"] == identifier)
                    if event["event"] == "llm_diagnostic":
                        if (
                            not self.service.voice_diagnostics.record(
                                self.job_id, identifier, event["diagnostic"]
                            )
                            and not job.get("hidden")
                            and not job.get("delete_outputs_pending")
                            and not diagnostic_failed
                        ):
                            diagnostic_failed = True
                            current["llm_diagnostic_error"] = "调用诊断保存失败，部分记录可能缺失"
                            # 诊断告警只发一次，且不经会因队列背压停止通话的push。
                            if self.attached:
                                with suppress(queue.Full):
                                    self.events.put_nowait(
                                        {
                                            "type": "diagnostic_error",
                                            "turn_id": identifier,
                                            "message": current["llm_diagnostic_error"],
                                        }
                                    )
                            with suppress(sqlite3.Error, OSError):
                                self.service._save(job)
                        return
                    if event["event"] == "llm_usage":
                        record_usage(current, event["usage"])
                        self.service._save(job)
                        return
                    check()
                    elapsed = self.service.config.monotonic() - started
                    if event["event"] == "delivery":
                        instruction = event.get("instruction")
                        if (
                            not isinstance(instruction, str)
                            or not 1 <= len(instruction.strip()) <= 120
                            or (
                                current.get("voice_instruction")
                                and current["voice_instruction"] != instruction
                            )
                        ):
                            raise ValueError("本轮语气格式无效或被重复更改")
                        current["voice_instruction"] = instruction
                        self.push(
                            {"type": "delivery", "turn_id": identifier, "instruction": instruction}
                        )
                    elif event["event"] == "text":
                        if (
                            not isinstance(event.get("text"), str)
                            or len(current["reply"] + event["text"]) > 240
                        ):
                            raise ValueError("回复文字超出限制")
                        current["reply"] += event["text"]
                        current.setdefault("first_text_seconds", elapsed)
                        self.push({"type": "text", "turn_id": identifier, "text": event["text"]})
                    elif event["event"] == "audio":
                        data = base64.b64decode(event["pcm"], validate=True)
                        if (
                            not data
                            or len(data) % 2
                            or len(data) > 65536
                            or event["sample_rate"] != 24000
                            or event["sequence"] != current.get("audio_chunks", 0)
                        ):
                            raise ValueError("语音片段格式或序号无效")
                        if len(audio) + len(data) > 24000 * 2 * 60:
                            raise ValueError("本轮语音超过60秒")
                        audio.extend(data)
                        current["generated_samples"] = len(audio) // 2
                        current["audio_chunks"] = current.get("audio_chunks", 0) + 1
                        current.setdefault("first_chunk_seconds", elapsed)
                        self.push(
                            {
                                "type": "audio",
                                "turn_id": identifier,
                                **{key: event[key] for key in ("pcm", "sample_rate", "sequence")},
                            }
                        )
                    self.service._save(job)

            if self.images and hasattr(self.runner, "bind_images"):
                self.runner.bind_images(
                    lambda prompt: self.images.submit(identifier, prompt, check),
                    self.images.context,
                )
            self.runner.answer(history, emit, check, self.alive)
            check()
            with self.service.lock:
                current = next(t for t in self._job()["chat_turns"] if t["id"] == identifier)
                if not current["reply"].strip() or not audio:
                    raise ValueError("没有生成完整文字或声音")
        except InterruptedError:
            status, error = "interrupted", "回答已打断"
        except Exception as exc:
            status, error = "failed", str(exc)[:1000]
        finally:
            prepared_relative = None
            prepared_info = None
            save_error = None
            if turn is not None and audio:
                with self.service.lock:
                    job_snapshot = dict(self._job())
                    relative = f"{self.job_id}/result_voice_{identifier}.wav"
                    path = self.service._path({"kind": "output", "path": relative})
                try:
                    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    with wave.open(str(path), "wb") as output:
                        output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                        output.writeframes(audio)
                    if not (
                        job_snapshot.get("cleanup_requested")
                        or job_snapshot.get("delete_outputs_pending")
                    ):
                        from minimax.speech_delivery import prepare_speech_output

                        path = prepare_speech_output(job_snapshot, path)
                        if path.suffix == ".mp3":
                            from minimax.audio_media import AudioMedia

                            prepared_info = AudioMedia.inspect(
                                path, max_duration=60.2, min_duration=0
                            )
                            if (prepared_info.sample_rate, prepared_info.channels) != (24000, 1):
                                raise ValueError("通话音频格式或时长无效")
                    prepared_relative = str(path.relative_to(self.service.roots["output"]))
                except (OSError, ValueError) as exc:
                    save_error = "保存语音失败：" + str(exc)[:900]
            with self.lock, self.service.lock:
                self.processing = False
                job = self._job()
                if turn is not None:
                    current = next(t for t in job["chat_turns"] if t["id"] == identifier)
                    # 插话可能在最后一次check之后到达，终态不可覆盖为completed。
                    if (
                        self.latest != identifier
                        or epoch != self.answer_epoch
                        or self.stop.is_set()
                    ):
                        status, error = "interrupted", "回答已打断"
                    if audio:
                        if save_error is not None:
                            status, error = "failed", save_error
                        elif prepared_relative is not None:
                            try:
                                file = self.service._output_file(
                                    job, prepared_relative, audio_info=prepared_info
                                )
                                if file is not None:
                                    current["chunks"] = [
                                        {
                                            "index": 0,
                                            "file_id": file["id"],
                                            "seconds": len(audio) / 48000,
                                        }
                                    ]
                            except (OSError, ValueError) as exc:
                                status, error = "failed", "保存语音失败：" + str(exc)[:900]
                    current.update(
                        status=status,
                        error=error,
                        elapsed_seconds=self.service.config.monotonic() - started,
                    )
                    current["heard_complete"] = (
                        status == "completed"
                        and current.get("played_samples", 0) == current.get("generated_samples", 0)
                        and bool(audio)
                    )
                    self.service._save(job)
                if error and status == "failed":
                    self.push({"type": "error", "turn_id": identifier, "message": error})
                if self.ramble and status == "failed":
                    job["ramble_paused"] = True
                    self.service._save(job)
                    self.ramble_state()
                self.push({"type": "turn_end", "turn_id": identifier, "status": status})
                self._snapshot()
                self.activity = self.service.config.monotonic()
                if self.latest == identifier and not self.stop.is_set():
                    self.phase("ready", identifier)
        if not self.stop.is_set() and any(
            getattr(worker, "closed", False) for worker in getattr(self.runner, "workers", [])
        ):
            raise RuntimeError("本地模型进程已退出，请重新开始通话")
