"""独立编排 SoulX Pro，复用推理进程并配回源语音。"""

import json
import math
import os
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import wave
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageOps

from minimax.lip_sync_geometry import LipSyncGeometry


class LipSyncRunner:
    def __init__(self, app: Path, python: Path, timeout: float = 600, *, models=None, worker=None):
        self.app = app.resolve()
        # venv 的 python 通常是软链，解析到基础解释器会丢失整个隔离环境。
        self.python = python.absolute()
        self.timeout = timeout
        self.models = Path(
            models or self.app.parent.parent / "models/SoulX-FlashHead-1_3B"
        ).resolve()
        self.worker = Path(
            worker or Path(__file__).resolve().parents[2] / "scripts/lip_sync_worker.py"
        )
        self._lock = threading.Lock()
        self._job_lock = threading.Lock()
        self._closed = False
        self._processes = set()
        self._worker = None
        self._worker_log = None

    @staticmethod
    def _stop(process):
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=3)
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()

    def close(self):
        with self._lock:
            self._closed = True
            processes = list(self._processes)
        for process in processes:
            self._stop(process)
        self._drop_worker()

    def _drop_worker(self):
        with self._lock:
            process = self._worker
        if process is not None:
            self._stop(process)
            with self._lock:
                for stream in (process.stdin, process.stdout):
                    if stream:
                        # 关闭有缓冲的 stdin 会再次 flush，不能让 EPIPE 阻断清理。
                        with suppress(OSError):
                            stream.close()
                self._processes.discard(process)
                self._worker = None
                if self._worker_log:
                    self._worker_log.close()
                    self._worker_log = None

    def release(self):
        """释放常驻进程和 CUDA 上下文；入口仍可继续接受新任务。"""
        with self._job_lock:
            self._drop_worker()

    def _execute(self, argv, timeout, *, cwd=None, env=None, log=None):
        # 注册与关闭互斥：关闭一旦开始，不能再遗漏新建的子进程。
        with self._lock:
            if self._closed:
                raise RuntimeError("对口型入口已停止")
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdout=log or subprocess.PIPE,
                stderr=subprocess.STDOUT if log else subprocess.PIPE,
                start_new_session=True,
                text=True,
            )
            self._processes.add(process)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, argv, stdout, stderr)
            return stdout
        except BaseException:
            self._stop(process)
            raise
        finally:
            with self._lock:
                self._processes.discard(process)

    def _probe(self, path):
        return json.loads(
            self._execute(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(path),
                ],
                timeout=20,
            )
        )

    def _get_worker(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("对口型入口已停止")
            if self._worker is not None and self._worker.poll() is None:
                return self._worker
        self._drop_worker()
        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.app)
        env["HF_HUB_OFFLINE"] = "1"
        env["TRANSFORMERS_OFFLINE"] = "1"
        env["OMP_NUM_THREADS"] = "4"
        env["TORCHINDUCTOR_COMPILE_THREADS"] = "2"
        env["TORCHINDUCTOR_CACHE_DIR"] = str(self.app / ".compile-cache")
        env["XDIT_LOGGING_LEVEL"] = "ERROR"
        runtime = self.app / ".runtime"
        runtime.mkdir(exist_ok=True)
        argv = [
            str(self.python),
            "-u",
            str(self.worker),
            "--app",
            str(self.app),
            "--models",
            str(self.models),
        ]
        with self._lock:
            if self._closed:
                raise RuntimeError("对口型入口已停止")
            self._worker_log = (runtime / "worker.log").open("a")
            try:
                self._worker = subprocess.Popen(
                    argv,
                    cwd=self.app,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=self._worker_log,
                    start_new_session=True,
                )
            except BaseException:
                self._worker_log.close()
                self._worker_log = None
                raise
            self._processes.add(self._worker)
            return self._worker

    def _infer(self, config: Path, log: Path):
        with self._job_lock:
            deadline = time.monotonic() + self.timeout
            for attempt in range(2):
                process = self._get_worker()
                accepted = False
                try:
                    process.stdin.write((json.dumps({"config": str(config)}) + "\n").encode())
                    process.stdin.flush()
                    data = b""
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ)
                        while True:
                            while b"\n" in data:
                                line, data = data.split(b"\n", 1)
                                response = json.loads(line)
                                if (
                                    isinstance(response, dict)
                                    and response.get("event") == "accepted"
                                ):
                                    accepted = True
                                    continue
                                if not isinstance(response, dict) or not response.get("ok"):
                                    message = (
                                        response.get("error", "无效响应")
                                        if isinstance(response, dict)
                                        else "无效响应"
                                    )
                                    raise RuntimeError(f"对口型失败：{message}；日志：{log}")
                                return response
                            remaining = deadline - time.monotonic()
                            if self._closed:
                                raise RuntimeError("对口型入口已停止")
                            if remaining <= 0:
                                raise subprocess.TimeoutExpired("SoulX worker", self.timeout)
                            # 另一线程关闭 fd 后，epoll 可能直接移除它而不唤醒等待者。
                            if not selector.select(min(remaining, 0.1)):
                                continue
                            part = os.read(process.stdout.fileno(), 4096)
                            if not part:
                                raise EOFError("推理进程退出")
                            data += part
                            if len(data) > 65536:
                                raise RuntimeError("对口型进程响应过大")
                except BaseException as error:
                    self._drop_worker()
                    # 空闲超时恰好与新请求交错：只有尚未接收任务时才允许重建一次。
                    if (
                        not accepted
                        and attempt == 0
                        and not self._closed
                        and isinstance(error, (EOFError, BrokenPipeError))
                    ):
                        continue
                    if isinstance(error, (OSError, ValueError, EOFError)):
                        raise RuntimeError(f"对口型进程已停止或响应无效，请查看 {log}") from error
                    raise

    def run(self, image: Path, audio: Path, output: Path) -> Path:
        image, audio, output = Path(image), Path(audio), Path(output)
        if output.exists():
            raise FileExistsError(f"输出目录已存在，拒绝覆盖：{output}")
        if (
            not (self.app / "generate_video.py").is_file()
            or not self.python.is_file()
            or not self.models.is_dir()
        ):
            raise FileNotFoundError(f"SoulX 运行环境或模型缺失：{self.app} / {self.models}")
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="lip-sync-", dir="/tmp") as temp:
            stage = Path(temp)
            with Image.open(image) as source:
                picture = ImageOps.exif_transpose(source).convert("RGB")
                geometry = LipSyncGeometry.from_size(*picture.size)
                width, height = geometry.output_size
                picture = geometry.prepare(picture)
                picture.save(stage / "portrait.png")
            try:
                data = self._probe(audio)
                track = next(s for s in data["streams"] if s["codec_type"] == "audio")
                seconds = float(track.get("duration") or data["format"]["duration"])
                if not math.isfinite(seconds) or not 0 < seconds <= 60:
                    raise ValueError("语音须为 0–60 秒，不会自动截断")
                self._execute(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-i",
                        str(audio.resolve()),
                        "-map",
                        "0:a:0",
                        "-vn",
                        "-c:a",
                        "pcm_s16le",
                        str(stage / "speech.wav"),
                    ],
                    timeout=30,
                )
            except (subprocess.SubprocessError, KeyError, StopIteration) as error:
                raise ValueError("音频无法解码或没有有效音轨") from error
            with wave.open(str(stage / "speech.wav")) as file:
                seconds = file.getnframes() / file.getframerate()
                if not 0 < seconds <= 60:
                    raise ValueError("语音须为 0–60 秒，不会自动截断")
            config = stage / "request.json"
            config.write_text(
                json.dumps(
                    {
                        "image": str(stage / "portrait.png"),
                        "audio": str(stage / "speech.wav"),
                        "output": str(stage / "result.mp4"),
                        "log": str(output.resolve() / "worker.log"),
                        "width": geometry.canvas_size[0],
                        "height": geometry.canvas_size[1],
                    }
                )
            )
            output.mkdir(parents=True, exist_ok=False)
            metrics = self._infer(config, output / "worker.log")
            result = stage / "result.mp4"
            if not result.is_file():
                raise RuntimeError(f"SoulX 未生成视频，请查看 {output / 'worker.log'}")
            try:
                upstream = self._probe(result)
                video = next(s for s in upstream["streams"] if s["codec_type"] == "video")
                video_seconds = float(video.get("duration") or upstream["format"]["duration"])
                if (
                    not math.isfinite(video_seconds)
                    or abs(video_seconds - seconds) > 0.1
                    or (int(video["width"]), int(video["height"])) != geometry.canvas_size
                ):
                    raise ValueError("SoulX 输出尺寸或画面时长与请求不符")
                # 对齐画幅直接复用视频；非对齐画幅仅裁回推理补边，音轨均从源 WAV 取。
                target = stage / "video.mp4"
                video_options = ["-c:v", "copy"]
                if geometry.needs_crop:
                    left, top, _right, _bottom = geometry.crop_box
                    video_options = [
                        "-vf",
                        f"crop={width}:{height}:{left}:{top},setsar=1",
                        "-c:v",
                        "libx264",
                        "-crf",
                        "18",
                        "-preset",
                        "fast",
                        "-pix_fmt",
                        "yuv420p",
                    ]
                self._execute(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-i",
                        str(result),
                        "-i",
                        str(stage / "speech.wav"),
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-t",
                        str(seconds),
                        *video_options,
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-movflags",
                        "+faststart",
                        str(target),
                    ],
                    timeout=90,
                )
                final = self._probe(target)
                final_video = next(s for s in final["streams"] if s["codec_type"] == "video")
                final_audio = next(s for s in final["streams"] if s["codec_type"] == "audio")
                if (
                    (int(final_video["width"]), int(final_video["height"])) != (width, height)
                    or abs(float(final_audio["duration"]) - seconds) > 0.05
                    or abs(float(final_video["duration"]) - seconds) > 0.05
                ):
                    raise ValueError("成片尺寸或音画时长不符")
            except (subprocess.SubprocessError, KeyError, StopIteration, ValueError) as error:
                raise RuntimeError(f"对口型视频验证失败：{error}") from error
            shutil.copyfile(target, output / "video.mp4")
            (output / "metadata.json").write_text(
                json.dumps(
                    {
                        **metrics,
                        "model": "SoulX-FlashHead Pro",
                        "width": width,
                        "height": height,
                        "source_size": list(geometry.source_size),
                        "canvas_size": list(geometry.canvas_size),
                        "alignment_crop": geometry.needs_crop,
                        "audio_seconds": seconds,
                        "elapsed_seconds": time.monotonic() - started,
                        "audio_source": "input audio, decoded to PCM16 then AAC",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return output / "video.mp4"
