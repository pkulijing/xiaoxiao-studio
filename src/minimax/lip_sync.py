"""独立编排 MuseTalk 官方图片推理，校验产物并配回源语音。"""

import json
import math
import os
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


class LipSyncRunner:
    def __init__(self, app: Path, python: Path, timeout: float = 600):
        self.app = app.resolve()
        # venv 的 python 通常是软链，解析到基础解释器会丢失整个隔离环境。
        self.python = python.absolute()
        self.timeout = timeout
        self._lock = threading.Lock()
        self._closed = False
        self._processes = set()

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

    def _infer(self, config: Path, result: Path, log: Path, batch_size: int):
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join([str(self.app), str(self.app / "musetalk/utils")])
        env["HF_HUB_OFFLINE"] = "1"
        env["TRANSFORMERS_OFFLINE"] = "1"
        env["OMP_NUM_THREADS"] = "4"
        env["TORCH_HOME"] = str(self.app / "models/torch")
        argv = [
            str(self.python),
            "-m",
            "scripts.inference",
            "--inference_config",
            str(config),
            "--result_dir",
            str(result),
            "--unet_model_path",
            "models/musetalkV15/unet.pth",
            "--unet_config",
            "models/musetalkV15/musetalk.json",
            "--version",
            "v15",
            "--use_float16",
            "--batch_size",
            str(batch_size),
            "--fps",
            "25",
        ]
        with log.open("w") as file:
            try:
                self._execute(argv, self.timeout, cwd=self.app, env=env, log=file)
            except subprocess.CalledProcessError as error:
                raise RuntimeError(
                    f"MuseTalk 推理失败（{error.returncode}），请查看 {log}"
                ) from error

    def run(self, image: Path, audio: Path, output: Path, batch_size: int = 8) -> Path:
        image, audio, output = Path(image), Path(audio), Path(output)
        if output.exists():
            raise FileExistsError(f"输出目录已存在，拒绝覆盖：{output}")
        if not (self.app / "scripts/inference.py").is_file() or not self.python.is_file():
            raise FileNotFoundError(f"MuseTalk 运行环境缺失：{self.app} / {self.python}")
        if not 1 <= batch_size <= 16:
            raise ValueError("batch_size 须在 1–16 之间")
        started = time.monotonic()
        # 上游会把路径拼进 shell 命令，所有传给它的媒体与输出都使用内部 ASCII 路径。
        with tempfile.TemporaryDirectory(prefix="musetalk-", dir="/tmp") as temp:
            stage = Path(temp)
            with Image.open(image) as source:
                picture = ImageOps.exif_transpose(source).convert("RGB")
                if min(picture.size) < 64 or max(picture.size) > 4096:
                    raise ValueError("图片边长须为 64–4096 像素")
                picture.thumbnail((1024, 1024))
                width, height = picture.size
                picture = ImageOps.expand(picture, border=(0, 0, width % 2, height % 2))
                width, height = picture.size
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
                        "portrait": {
                            "video_path": str(stage / "portrait.png"),
                            "audio_path": str(stage / "speech.wav"),
                            "result_name": "result.mp4",
                        }
                    }
                )
            )
            output.mkdir(parents=True, exist_ok=False)
            self._infer(config, stage / "results", output / "worker.log", batch_size)
            result = stage / "results/v15/result.mp4"
            if not result.is_file():
                raise RuntimeError(f"MuseTalk 未生成视频，请查看 {output / 'worker.log'}")
            try:
                upstream = self._probe(result)
                video = next(s for s in upstream["streams"] if s["codec_type"] == "video")
                video_seconds = float(video.get("duration") or upstream["format"]["duration"])
                if not math.isfinite(video_seconds) or abs(video_seconds - seconds) > 0.1:
                    raise ValueError("MuseTalk 输出画面时长与语音不符")
                # 最多补齐不足一帧的尾部；音轨明确从源 WAV 取，不使用模型结果中的音轨。
                target = stage / "video.mp4"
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
                        "-vf",
                        "tpad=stop_mode=clone:stop_duration=0.1",
                        "-t",
                        str(seconds),
                        "-c:v",
                        "libx264",
                        "-crf",
                        "18",
                        "-pix_fmt",
                        "yuv420p",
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
                        "model": "MuseTalk 1.5",
                        "width": width,
                        "height": height,
                        "audio_seconds": seconds,
                        "elapsed_seconds": time.monotonic() - started,
                        "batch_size": batch_size,
                        "audio_source": "input audio, decoded to PCM16 then AAC",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return output / "video.mp4"
