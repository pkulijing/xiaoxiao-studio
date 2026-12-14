"""不调用模型的音频转换与顺序拼接，复用素材的来源和清理生命周期。"""

import json
import math
import os
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from uuid import uuid4

from minimax.audio_source_routes import SourceTooLargeError


class AudioToolsCancelled(ValueError):
    """The request was cancelled before its result was published."""


class AudioTools:
    MAX_BYTES = 200 * 1024 * 1024
    MAX_DURATION = 3600
    MAX_FILES = 20
    SAMPLE_RATE = 44100
    CHANNELS = 2

    def __init__(self, service):
        self.service = service

    def convert(self, stream, filename, *, cancel_event=None):
        if Path(filename or "").suffix.lower() != ".wav":
            raise ValueError("转换只支持 WAV 文件")
        return self._create([(stream, filename)], "mp3", merge=False, cancel_event=cancel_event)

    def merge(self, sources, output_format="mp3", *, cancel_event=None):
        if not 2 <= len(sources) <= self.MAX_FILES:
            raise ValueError("请选择 2～20 个 MP3 或 WAV 文件")
        return self._create(sources, output_format, merge=True, cancel_event=cancel_event)

    def _create(self, sources, output_format, *, merge, cancel_event):
        self._check_cancelled(cancel_event)
        if output_format not in {"mp3", "wav"}:
            raise ValueError("输出格式只支持 MP3 或 WAV")
        relative = f"{uuid4()}.{output_format}"
        destination = self.service._path({"kind": "input", "path": relative})
        published = False
        try:
            with tempfile.TemporaryDirectory(
                prefix=".audio-tools-", dir=destination.parent
            ) as folder:
                directory = Path(folder)
                total_bytes, total_duration = 0, 0.0
                normalized = []
                for index, (stream, name) in enumerate(sources):
                    self._check_cancelled(cancel_event)
                    suffix = Path(name or "").suffix.lower()
                    if suffix not in {".wav", ".mp3"}:
                        raise ValueError("只支持 MP3 或 WAV 文件")
                    source = directory / f"source-{index}{suffix}"
                    with source.open("xb") as target:
                        while chunk := stream.read(1024 * 1024):
                            self._check_cancelled(cancel_event)
                            total_bytes += len(chunk)
                            if total_bytes > self.MAX_BYTES:
                                raise SourceTooLargeError("音频文件合计超过 200 MiB 上限")
                            target.write(chunk)
                    info = self._inspect(source, cancel_event=cancel_event)
                    expected_container = "wav" if suffix == ".wav" else "mp3"
                    if expected_container not in info["format"]["format_name"].split(","):
                        raise ValueError("音频实际格式与文件扩展名不符")
                    duration = self._duration(info)
                    if total_duration + duration > self.MAX_DURATION + 0.1:
                        raise ValueError("音频总时长不能超过 60 分钟")
                    pcm = directory / f"pcm-{index}.wav"
                    self._run(
                        [
                            "-xerror",
                            "-protocol_whitelist",
                            "file,pipe",
                            "-i",
                            str(source),
                            "-map",
                            "0:a:0",
                            "-vn",
                            "-map_metadata",
                            "-1",
                            "-ar",
                            str(self.SAMPLE_RATE),
                            "-ac",
                            str(self.CHANNELS),
                            "-t",
                            str(self.MAX_DURATION - total_duration + 0.1),
                            "-c:a",
                            "pcm_s16le",
                            str(pcm),
                        ],
                        timeout=max(120, duration * 2),
                        cancel_event=cancel_event,
                    )
                    with wave.open(str(pcm)) as reader:
                        decoded = reader.getnframes() / reader.getframerate()
                    if decoded <= 0 or total_duration + decoded > self.MAX_DURATION + 0.001:
                        raise ValueError("音频总时长须大于零且不能超过 60 分钟")
                    # MP3 编码延迟/尾部填充通常不足两帧；明显少于容器声明时长意味着截断。
                    if decoded + 0.15 < duration:
                        raise ValueError("音频内容不完整，解码时长短于文件声明")
                    total_duration += decoded
                    normalized.append(pcm)
                # 只将自行生成的相对路径交给 concat，不解释上传文件中的外部引用。
                manifest = directory / "inputs.txt"
                manifest.write_text("".join(f"file '{path.name}'\n" for path in normalized))
                stage = directory / f"result.{output_format}"
                codec = (
                    ["-c:a", "libmp3lame", "-b:a", "128k"]
                    if output_format == "mp3"
                    else ["-c:a", "pcm_s16le"]
                )
                self._run(
                    [
                        "-f",
                        "concat",
                        "-safe",
                        "1",
                        "-protocol_whitelist",
                        "file,pipe",
                        "-i",
                        str(manifest),
                        "-map",
                        "0:a:0",
                        "-map_metadata",
                        "-1",
                        *codec,
                        str(stage),
                    ],
                    timeout=max(120, total_duration * 2),
                    cancel_event=cancel_event,
                )
                actual_duration = self._duration(self._inspect(stage, cancel_event=cancel_event))
                if abs(actual_duration - total_duration) > 0.15:
                    raise ValueError("输出音频时长校验失败，请重试")
                self._check_cancelled(cancel_event)
                os.link(stage, destination)
                published = True
            basename = Path((sources[0][1] or "音频.wav").replace("\\", "/")).stem
            basename = "".join(c for c in basename if c.isprintable()).strip()[:200] or "音频"
            display_name = f"{basename}{'-合并' if merge else ''}.{output_format}"
            with self.service.lock:
                self._check_cancelled(cancel_event)
                return self.service._register(
                    "input",
                    relative,
                    0,
                    0,
                    "audio/mpeg" if output_format == "mp3" else "audio/wav",
                    actual_duration,
                    self.SAMPLE_RATE,
                    self.CHANNELS,
                    display_name=display_name,
                )
        except BaseException:
            if published:
                destination.unlink(missing_ok=True)
            raise

    @staticmethod
    def _duration(info):
        try:
            duration = float(info["format"]["duration"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("无法读取音频时长") from exc
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("音频时长无效")
        return duration

    @staticmethod
    def _inspect(path, *, cancel_event=None):
        try:
            stdout = AudioTools._process(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-show_format",
                    "-show_streams",
                    "-of",
                    "json",
                    str(path),
                ],
                timeout=30,
                cancel_event=cancel_event,
            )
            info = json.loads(stdout)
            streams = info.get("streams", [])
            audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
            other = [stream for stream in streams if stream.get("codec_type") != "audio"]
            if len(audio) != 1 or any(
                stream.get("codec_type") != "video"
                or stream.get("disposition", {}).get("attached_pic") != 1
                for stream in other
            ):
                raise ValueError("请上传仅含单条音轨的 MP3 或 WAV 文件（允许专辑封面）")
            return info
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            raise ValueError("音频无法解码，请确认文件有效且 ffmpeg 可用") from exc

    @staticmethod
    def _run(arguments, *, timeout, cancel_event=None):
        try:
            AudioTools._process(
                ["ffmpeg", "-v", "error", "-nostdin", *arguments],
                timeout=timeout,
                cancel_event=cancel_event,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("音频处理失败，请确认文件可完整解码且 ffmpeg 可用") from exc

    @staticmethod
    def _check_cancelled(cancel_event):
        if cancel_event is not None and cancel_event.is_set():
            raise AudioToolsCancelled("音频处理已取消")

    @staticmethod
    def _process(arguments, *, timeout, cancel_event=None):
        AudioTools._check_cancelled(cancel_event)
        process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.monotonic() + timeout
        try:
            while True:
                AudioTools._check_cancelled(cancel_event)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(arguments, timeout)
                try:
                    stdout, stderr = process.communicate(timeout=min(0.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
                AudioTools._check_cancelled(cancel_event)
                if process.returncode:
                    raise subprocess.CalledProcessError(
                        process.returncode, arguments, stdout, stderr
                    )
                return stdout
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()
