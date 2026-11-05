"""有界读取本地视频信息，拒绝无音轨或无法解析的结果。"""

import json
import math
import subprocess
from pathlib import Path


class MediaProbe:
    @staticmethod
    def video(path: Path) -> tuple[int, int, float]:
        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name,width,height,duration:format=duration",
                    "-of",
                    "json",
                    str(path),
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            data = json.loads(result.stdout)
            video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
            audio = next(stream for stream in data["streams"] if stream["codec_type"] == "audio")
            width, height = int(video["width"]), int(video["height"])
            duration = float(video.get("duration") or data["format"]["duration"])
            audio_duration = float(audio.get("duration") or data["format"]["duration"])
            if (
                video.get("codec_name") != "h264"
                or width <= 0
                or height <= 0
                or not math.isfinite(duration)
                or not 2 <= duration <= 8.001
                or not math.isfinite(audio_duration)
                or abs(audio_duration - duration) > 0.05
            ):
                raise ValueError("视频编码、时长或音轨不符合要求")
            return width, height, duration
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            TypeError,
            StopIteration,
        ) as exc:
            raise ValueError(
                "视频无法读取或不符合要求，请确认 ffprobe 可用、MP4 有音轨且长度为 2～8 秒"
            ) from exc
