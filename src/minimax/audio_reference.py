"""Extract only a bounded local audio reference from a streamed media upload."""

import json
import math
import re
import subprocess
import tempfile
from pathlib import Path
from typing import BinaryIO, Protocol

from minimax.audio_media import AudioMedia


class AssetUploader(Protocol):
    def upload(self, content: bytes, filename: str) -> dict: ...


class ReferenceTooLargeError(ValueError):
    pass


class AudioReference:
    MAX_BYTES = 200 * 1024**2
    FORMATS = {
        ".wav": {"wav"},
        ".mp3": {"mp3"},
        ".flac": {"flac"},
        ".mp4": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
        ".m4a": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
        ".webm": {"matroska", "webm"},
        ".ogg": {"ogg"},
    }
    DEMUXERS = "wav,mp3,flac,mov,matroska,webm,ogg"

    @staticmethod
    def validate_range(start: float, end: float) -> None:
        if (
            not math.isfinite(start)
            or not math.isfinite(end)
            or start < 0
            or not 5 - 1e-9 <= end - start <= 30 + 1e-9
        ):
            raise ValueError("请选择有效的 5～30 秒音频片段，起点不得小于 0")

    @classmethod
    def probe(cls, source: Path, suffix: str) -> float | None:
        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-format_whitelist",
                    cls.DEMUXERS,
                    "-probesize",
                    "5000000",
                    "-analyzeduration",
                    "10000000",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(source),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            data = json.loads(result.stdout)
            formats = set(data["format"]["format_name"].split(","))
            if not formats & cls.FORMATS[suffix]:
                raise ValueError("文件实际类型与扩展名不符")
            audio = [stream for stream in data["streams"] if stream.get("codec_type") == "audio"]
            if not audio:
                raise ValueError("文件没有可用音轨，请选择带声音的视频或音频")
            duration = audio[0].get("duration") or data["format"].get("duration")
            # Browser MediaRecorder WebM can legitimately omit its duration.
            # The selected decoded WAV is checked against the requested length.
            if duration in (None, "N/A"):
                return None
            seconds = float(duration)
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("媒体时长无效")
            return seconds
        except (
            OSError,
            subprocess.SubprocessError,
            KeyError,
            TypeError,
            json.JSONDecodeError,
        ) as exc:
            raise ValueError("无法读取媒体，请上传有效的本地音频或视频") from exc

    @classmethod
    def create(
        cls,
        service: AssetUploader,
        stream: BinaryIO,
        filename: str | None,
        start: float,
        end: float,
    ) -> dict:
        cls.validate_range(start, end)
        basename = Path((filename or "recording.webm").replace("\\", "/")).name
        suffix = Path(basename).suffix.lower()
        if suffix not in cls.FORMATS:
            raise ValueError("只支持 MP3、MP4、WAV、FLAC、M4A、WebM 或 Ogg")
        stem = re.sub(r"[^\w .()-]", "", Path(basename).stem).strip(" .")[:100] or "录音"
        display_name = f"{stem}_{start:g}-{end:g}s.wav"
        with tempfile.TemporaryDirectory(prefix="audio-reference-") as directory:
            folder = Path(directory)
            source, cropped, normalized = (
                folder / ("source" + suffix),
                folder / "clip.wav",
                folder / "normalized.wav",
            )
            total = 0
            with source.open("xb") as destination:
                while chunk := stream.read(min(1024 * 1024, cls.MAX_BYTES - total + 1)):
                    total += len(chunk)
                    if total > cls.MAX_BYTES:
                        raise ReferenceTooLargeError("源文件超过 200 MiB 上限")
                    destination.write(chunk)
            if not total:
                raise ValueError("上传文件为空")
            duration = cls.probe(source, suffix)
            if duration is not None and end > duration + 0.1:
                raise ValueError("所选片段超出音频时长")
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-xerror",
                        "-nostdin",
                        "-n",
                        "-protocol_whitelist",
                        "file,pipe",
                        "-format_whitelist",
                        cls.DEMUXERS,
                        "-ss",
                        f"{start:.6f}",
                        "-i",
                        str(source),
                        "-map",
                        "0:a:0",
                        "-t",
                        f"{end - start:.6f}",
                        "-vn",
                        "-ac",
                        "1",
                        "-ar",
                        "24000",
                        "-c:a",
                        "pcm_s16le",
                        "-map_metadata",
                        "-1",
                        "-f",
                        "wav",
                        str(cropped),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("所选片段无法解码或处理超时，请换一段录音") from exc
            info = AudioMedia.inspect(cropped, max_duration=30.2)
            if abs(info.duration - (end - start)) > 0.15:
                raise ValueError("所选片段不完整，请缩短范围或调整起止时间")
            AudioMedia.normalize(cropped, normalized)
            # Only the selected 5–30 seconds (at most ~1.4 MiB PCM) enters memory;
            # the potentially long original upload is discarded with this folder.
            return service.upload(normalized.read_bytes(), display_name)
