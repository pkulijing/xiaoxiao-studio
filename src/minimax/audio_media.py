"""有界地解码音频，输入统一为 24 kHz 单声道 PCM WAV。"""

import array
import json
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AudioInfo:
    duration: float
    sample_rate: int
    channels: int


class AudioMedia:
    @classmethod
    def validate_output(
        cls,
        path: Path,
        *,
        max_duration: float = 180,
        expected_duration: float | None = None,
        duration_tolerance: float = 0.25,
    ) -> AudioInfo:
        info = cls.inspect(path, max_duration=max_duration)
        if (
            expected_duration is not None
            and abs(info.duration - expected_duration) > duration_tolerance
        ):
            raise ValueError("换声输出时长与源录音不一致，可能缺失尾部")
        try:
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-xerror",
                    "-nostdin",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(path),
                    "-map",
                    "0:a:0",
                    "-t",
                    str(max_duration + 1),
                    "-ac",
                    "1",
                    "-ar",
                    "24000",
                    "-f",
                    "s16le",
                    "pipe:1",
                ],
                check=True,
                capture_output=True,
                timeout=max(30, max_duration / 4),
            )
            samples = array.array("h", result.stdout)
            if abs(len(samples) / 24000 - info.duration) > 0.1:
                raise ValueError("模型音频未完整解码，时长与容器不一致")
            if len(samples) < 7200 or max(abs(value) for value in samples) < 8:
                raise ValueError("模型输出为静音或有效音频过短")
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("模型音频输出无法完整解码") from exc
        return info

    @staticmethod
    def inspect(
        path: Path,
        *,
        max_duration: float = 180,
        browser_recording: bool = False,
        min_duration: float = 0.3,
    ) -> AudioInfo | None:
        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(path),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            data = json.loads(result.stdout)
            formats = {"wav", "mp3", "flac"}
            if browser_recording:
                formats |= {"mov", "mp4", "m4a", "matroska", "webm", "ogg"}
            if not set(data["format"]["format_name"].split(",")) & formats:
                raise ValueError("只支持 WAV、MP3 或 FLAC 音频")
            streams = [s for s in data["streams"] if s["codec_type"] == "audio"]
            if len(streams) != 1 or any(
                s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
                for s in data["streams"]
            ):
                raise ValueError("请上传单音轨纯音频")
            stream = streams[0]
            sample_rate, channels = int(stream["sample_rate"]), int(stream["channels"])
            if not 8000 <= sample_rate <= 192000 or channels not in {1, 2}:
                raise ValueError("音频须为 8～192 kHz、单声道或双声道")
            duration = stream.get("duration") or data["format"].get("duration")
            # MediaRecorder 的流式 WebM 可以没有容器时长，解码后仍须校验上限。
            if browser_recording and duration in (None, "N/A"):
                return None
            info = AudioInfo(
                float(duration),
                sample_rate,
                channels,
            )
            if (
                not math.isfinite(info.duration)
                or not min_duration <= info.duration <= max_duration
                or info.duration <= 0
            ):
                if min_duration > 0:
                    raise ValueError(f"音频时长须为 {min_duration:g}～{max_duration:g} 秒")
                raise ValueError(f"音频时长须大于 0 且不超过 {max_duration:g} 秒")
            return info
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, OverflowError) as exc:
            raise ValueError("音频无法读取，请上传有效的 WAV、MP3 或 FLAC") from exc

    @classmethod
    def prepare(
        cls,
        source: Path,
        destination: Path,
        *,
        max_duration: float = 90,
        browser_recording: bool = False,
        trim_to_limit: bool = False,
    ) -> AudioInfo:
        if destination.exists():
            raise FileExistsError(f"音频目标已存在：{destination}")
        original = cls.inspect(
            source,
            max_duration=float("inf") if trim_to_limit else max_duration,
            browser_recording=browser_recording,
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="audio-", dir=destination.parent) as folder:
            normalized = Path(folder) / "normalized.wav"
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-xerror",
                        "-protocol_whitelist",
                        "file,pipe",
                        "-i",
                        str(source),
                        "-map",
                        "0:a:0",
                        "-t",
                        str(max_duration if trim_to_limit else max_duration + 1),
                        "-ac",
                        "1",
                        "-ar",
                        "24000",
                        "-c:a",
                        "pcm_s16le",
                        "-map_metadata",
                        "-1",
                        str(normalized),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=max(30, max_duration / 4),
                )
                info = cls.inspect(normalized, max_duration=max_duration)
                if original is not None:
                    expected = (
                        min(original.duration, max_duration) if trim_to_limit else original.duration
                    )
                    if abs(info.duration - expected) > 0.1:
                        raise ValueError("音频解码不完整，时长与原始录音不一致")
                # 解码后再检查，不能仅凭容器时长或 ffprobe 成功视为有效输入。
                import wave

                with wave.open(str(normalized), "rb") as handle:
                    samples = array.array("h", handle.readframes(handle.getnframes()))
                if not samples or max(abs(value) for value in samples) < 8:
                    raise ValueError("音频为静音或音量过低")
                with destination.open("xb") as output:
                    try:
                        with normalized.open("rb") as input_stream:
                            shutil.copyfileobj(input_stream, output, length=1024 * 1024)
                    except BaseException:
                        destination.unlink(missing_ok=True)
                        raise
                return info
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("音频解码失败") from exc

    normalize = prepare
