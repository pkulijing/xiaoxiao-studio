"""有界读取本地视频信息，拒绝无音轨或无法解析的结果。"""

import json
import math
import subprocess
from pathlib import Path


class MediaProbe:
    @staticmethod
    def video(
        path: Path, *, min_duration: float = 2, max_duration: float = 8.001
    ) -> tuple[int, int, float]:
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
                or not min_duration <= duration <= max_duration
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
                f"视频无法读取或不符合要求，请确认 ffprobe 可用、MP4 有音轨且长度为 {min_duration:g}～{max_duration:g} 秒"
            ) from exc

    @staticmethod
    def head_swap(path: Path, expected_frames: int, expected_audio: bool) -> tuple[int, int, float]:
        from fractions import Fraction

        from minimax.head_swap_media import read_video_metadata

        try:
            data = read_video_metadata(path)
            video = next(s for s in data["streams"] if s["codec_type"] == "video")
            audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
            width, height = int(video["width"]), int(video["height"])
            duration = float(video.get("duration") or data["format"]["duration"])
            if (
                video.get("codec_name") != "h264"
                or int(video["nb_frames"]) != expected_frames
                or Fraction(video["r_frame_rate"]) != 24
                or min(width, height) <= 0
                or not math.isfinite(duration)
                or abs(duration - expected_frames / 24) > 1 / 24
                or (audio is not None) != expected_audio
            ):
                raise ValueError("换头视频帧数、尺寸、时长或音轨不符")
            if audio is not None:
                audio_duration = float(audio.get("duration") or data["format"]["duration"])
                if not math.isfinite(audio_duration) or abs(audio_duration - duration) > 0.05:
                    raise ValueError("换头视频音轨与画面时长不符")
            return width, height, duration
        except (KeyError, StopIteration, TypeError, ZeroDivisionError) as exc:
            raise ValueError("换头视频无法读取或缺少必要媒体信息") from exc
