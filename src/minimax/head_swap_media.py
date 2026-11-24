"""为整头替换准备有界短片，原文件与帧数保持可追溯。"""

import json
import math
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    duration: float
    has_audio: bool
    frame_count: int
    sample_frames: int


def read_video_metadata(path: Path) -> dict:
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
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("视频无法读取，请上传有效 MP4") from exc


class HeadSwapMedia:
    @staticmethod
    def inspect(path: Path, *, min_seconds: float = 2, max_seconds: float = 8.001) -> VideoInfo:
        try:
            data = read_video_metadata(path)
            if "mp4" not in data["format"]["format_name"].split(","):
                raise ValueError("只支持 MP4 视频")
            video = next(
                s
                for s in data["streams"]
                if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
            )
            width, height = int(video["width"]), int(video["height"])
            sar = video.get("sample_aspect_ratio", "1:1")
            pixel_ratio = (
                1.0 if sar in {None, "N/A", "0:1"} else float(Fraction(sar.replace(":", "/")))
            )
            if not math.isfinite(pixel_ratio) or pixel_ratio <= 0:
                raise ValueError("视频像素比例无效")
            width = round(width * pixel_ratio)
            # 手机 MP4 常以横向编码 + Display Matrix 保存竖屏；ffmpeg 会自动旋转。
            rotation = float(
                next(
                    (
                        item["rotation"]
                        for item in video.get("side_data_list", [])
                        if "rotation" in item
                    ),
                    video.get("tags", {}).get("rotate", 0),
                )
            )
            if not math.isfinite(rotation) or abs(rotation / 90 - round(rotation / 90)) > 1e-4:
                raise ValueError("视频旋转角度不支持，请先导出标准 MP4")
            if round(rotation / 90) % 2:
                width, height = height, width
            duration = float(video.get("duration") or data["format"]["duration"])
            if not math.isfinite(duration) or not min_seconds <= duration <= max_seconds:
                raise ValueError(f"原视频须为 {min_seconds:g}～{max_seconds:g} 秒，请先截取短片")
            if min(width, height) < 16 or max(width, height) > 8192 or width * height > 24_000_000:
                raise ValueError("视频尺寸过大或过小，请先缩小到常规分辨率")
            frames = max(1, round(duration * 24))
            return VideoInfo(
                width,
                height,
                duration,
                any(s["codec_type"] == "audio" for s in data["streams"]),
                frames,
                frames + (5 - frames % 17) % 17,
            )
        except (KeyError, StopIteration, TypeError, OverflowError, ZeroDivisionError) as exc:
            raise ValueError("视频信息不完整，请上传有效 MP4") from exc

    @classmethod
    def prepare(cls, source: Path, destination: Path) -> VideoInfo:
        info = cls.inspect(source)
        scale = min(1.0, 1024 / max(info.width, info.height))
        width, height = (
            max(32, math.ceil(side * scale / 32) * 32) for side in (info.width, info.height)
        )
        content_width, content_height = (
            max(2, math.floor(side * scale / 2) * 2) for side in (info.width, info.height)
        )
        duration = info.frame_count / 24
        # 独占创建防止覆盖已有文件；后续只重写本次拥有的空文件。
        with destination.open("xb"):
            pass
        filters = (
            f"scale={content_width}:{content_height},setsar=1,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,"
            f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={info.sample_frames},setpts=PTS-STARTPTS"
        )
        args = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-vf",
            filters,
            "-frames:v",
            str(info.sample_frames),
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
        ]
        if info.has_audio:
            args += [
                "-map",
                "0:a:0",
                "-af",
                f"apad,atrim=duration={duration},asetpts=PTS-STARTPTS",
                "-c:a",
                "aac",
                "-ar",
                "44100",
            ]
        else:
            args += ["-an"]
        args += ["-map_metadata", "-1", "-movflags", "+faststart", str(destination)]
        try:
            subprocess.run(args, capture_output=True, check=True, timeout=60)
            prepared = read_video_metadata(destination)
            video = next(s for s in prepared["streams"] if s["codec_type"] == "video")
            if int(video["nb_frames"]) != info.sample_frames or (
                int(video["width"]),
                int(video["height"]),
            ) != (width, height):
                raise ValueError("视频预处理帧数或尺寸不符")
            return VideoInfo(
                width, height, duration, info.has_audio, info.frame_count, info.sample_frames
            )
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            StopIteration,
            TypeError,
        ) as exc:
            destination.unlink(missing_ok=True)
            raise ValueError("视频预处理失败，请确认视频可解码且 ffmpeg 可用") from exc
