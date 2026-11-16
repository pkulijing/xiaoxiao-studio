"""单消费者按序识别用户输入；回答取消不取消已收完整的话语。"""

import threading
from collections import deque


class VoiceRecognition:
    MAX_BYTES = 32000 * 60

    def __init__(self, call):
        self.call = call
        self.queue = deque()
        self.bytes = 0
        self.active = False
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self.run, name="voice-recognition")

    def submit(self, identifier, pcm, text=None, *, final=True):
        with self.call.lock:
            size = len(pcm) if pcm else 0
            if self.bytes + size > self.MAX_BYTES:
                raise ValueError("识别队列已满，录音已保存，请等待处理")
            self.bytes += size
            self.queue.append((identifier, pcm, text, final))
            self.wake.set()
            self.call.push({"type": "input_progress", "recognition_seconds": self.bytes / 32000})

    def run(self):
        call = self.call
        try:
            while not call.stop.is_set():
                with call.lock:
                    item = self.queue.popleft() if self.queue else None
                    self.active = item is not None
                    self.wake.clear()
                if item is None:
                    self.wake.wait(0.1)
                    continue
                identifier, pcm, text, final = item
                started = call.service.config.monotonic()
                try:
                    if pcm is not None:
                        call.push({"type": "phase", "phase": "transcribing", "turn_id": identifier})
                        text = call.runner.transcribe(pcm, call.alive)
                    call.alive()
                    boundary = pcm is None and text == ""
                    if not boundary and (not isinstance(text, str) or not text.strip()):
                        raise ValueError("没有识别到有效短句，原始录音已保留")
                    with call.lock, call.service.lock:
                        job = call._job()
                        turn = next((t for t in job["chat_turns"] if t["id"] == identifier), None)
                        if turn is None and boundary:
                            continue
                        if turn is None:
                            if len(job["chat_turns"]) >= call.MAX_TURNS:
                                raise ValueError("本会话已达到60轮，录音已保存，请开始新通话")
                            turn = {
                                "id": identifier,
                                "user": "",
                                "reply": "",
                                "chunks": [],
                                "status": "waiting",
                                "error": None,
                                "generated_samples": 0,
                                "played_samples": 0,
                                "heard_complete": False,
                                "asr_seconds": 0,
                            }
                            job["chat_turns"].append(turn)
                        turn["user"] += text.strip()
                        turn["asr_seconds"] += call.service.config.monotonic() - started
                        if identifier != call.latest:
                            turn.update(status="interrupted", error="用户继续说话，输入已保留")
                        call.service._save(job)
                        call.push(
                            {"type": "transcript", "turn_id": identifier, "text": turn["user"]}
                        )
                        call._snapshot()
                        if final and identifier == call.latest:
                            call.pending = (identifier, None, turn["user"])
                except InterruptedError:
                    if call.stop.is_set():
                        return
                    raise
                except Exception as exc:
                    call.push({"type": "error", "turn_id": identifier, "message": str(exc)[:500]})
                    if any(
                        getattr(w, "closed", False) for w in getattr(call.runner, "workers", [])
                    ):
                        raise
                finally:
                    with call.lock:
                        self.bytes -= len(pcm) if pcm else 0
                        self.active = False
                        call.push(
                            {"type": "input_progress", "recognition_seconds": self.bytes / 32000}
                        )
                        call.wake.set()
        except Exception as exc:
            if not call.stop.is_set():
                call.background_error = str(exc)[:1000]
                call.stop.set()
                call.wake.set()
