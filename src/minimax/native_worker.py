"""有界JSON行协议；同一会话复用外部模型进程，停止时回收整个进程组。"""

import json
import os
import selectors
import signal
import subprocess
import threading
import time
from contextlib import suppress


class NativeWorker:
    def __init__(self, argv, *, cwd, log, timeout=600, env=None):
        self.argv, self.cwd, self.log = argv, cwd, log
        self.timeout, self.env = timeout, env
        self.lock = threading.Lock()
        self.exchange = threading.Lock()
        self.process = None
        self.stream = None
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def _start(self):
        with self.lock:
            if self.closed:
                raise RuntimeError("本地模型会话已停止")
            if self.process is None:
                self.stream = self.log.open("ab")
                try:
                    self.process = subprocess.Popen(
                        self.argv,
                        cwd=self.cwd,
                        env=self.env,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=self.stream,
                        start_new_session=True,
                    )
                except BaseException:
                    self.stream.close()
                    raise
            return self.process

    def close(self):
        with self.lock:
            if self.closed and (self.process is None or self.process.poll() is not None):
                return
            self.closed = True
            process = self.process
        if process is not None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=3)
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)
            for stream in (process.stdin, process.stdout):
                with suppress(OSError):
                    stream.close()
        if self.stream:
            self.stream.close()

    def events(self, payload, *, check=lambda: None):
        with self.exchange:
            check()
            process = self._start()
            deadline, buffer = time.monotonic() + self.timeout, b""
            try:
                process.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
                process.stdin.flush()
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while True:
                        check()
                        if self.closed:
                            raise InterruptedError("本地模型会话已停止")
                        if time.monotonic() >= deadline:
                            raise TimeoutError("本地模型响应超时")
                        if not selector.select(0.1):
                            continue
                        block = os.read(process.stdout.fileno(), 65536)
                        if not block:
                            raise RuntimeError("本地模型提前退出，已完成片段保留")
                        buffer += block
                        if len(buffer) > 1024 * 1024:
                            raise RuntimeError("本地模型响应过大")
                        while b"\n" in buffer:
                            line, buffer = buffer.split(b"\n", 1)
                            try:
                                event = json.loads(line)
                            except (ValueError, UnicodeError) as error:
                                raise RuntimeError("本地模型响应格式无效") from error
                            if not isinstance(event, dict) or not isinstance(
                                event.get("event"), str
                            ):
                                raise RuntimeError("本地模型响应格式无效")
                            if event["event"] == "error":
                                raise RuntimeError(str(event.get("message", "本地模型失败"))[:500])
                            yield event
                            if event["event"] == "done":
                                return
            except BaseException:
                self.close()
                raise
