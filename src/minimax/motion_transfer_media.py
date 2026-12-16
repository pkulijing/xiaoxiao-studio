"""为 Wan-Animate-2 全身动作迁移准备有界短片，保证分辨率为 16 的倍数且帧数对齐 4k+1。"""

import math
import subprocess
from pathlib import Path

from minimax.head_swap_media import VideoInfo, read_video_metadata


class MotionTransferMedia:
    MIN_SECONDS = 1.0
    MAX_SECONDS = 3.4
    MAX_LONG_EDGE = 768
    MAX_AREA = 480 * 768
    MAX_FRAMES = 81
    FPS = 24

    @classmethod
    def align_frames(cls, frames: int) -> int:
        if frames < 1:
            raise ValueError("视频帧数必须大于 0")
        return min(cls.MAX_FRAMES, max(5, ((frames - 1 + 3) // 4) * 4 + 1))

    @classmethod
    def target_size(cls, width: int, height: int) -> tuple[int, int]:
        if width < 16 or height < 16:
            raise ValueError("视频分辨率过小，最短边须至少为 16 像素")
        scale = min(
            1.0,
            cls.MAX_LONG_EDGE / max(width, height),
            math.sqrt(cls.MAX_AREA / (width * height)),
        )
        out_w, out_h = (max(256, int(side * scale // 16) * 16) for side in (width, height))
        while out_w * out_h > cls.MAX_AREA and max(out_w, out_h) > 256:
            if out_w >= out_h:
                out_w = max(256, out_w - 16)
            else:
                out_h = max(256, out_h - 16)
        return out_w, out_h

    @classmethod
    def inspect(
        cls,
        path: Path,
        *,
        min_seconds: float = MIN_SECONDS,
        max_seconds: float = MAX_SECONDS,
        clamp_frames: bool = True,
    ) -> VideoInfo:
        from fractions import Fraction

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
                max_label = (
                    "3.4"
                    if max_seconds == cls.MAX_SECONDS
                    else str(int(max_seconds))
                    if 0 <= max_seconds - int(max_seconds) < 0.01
                    else f"{max_seconds:g}"
                )
                raise ValueError(
                    f"动作迁移原视频须为 {min_seconds:g}～{max_label} 秒，请先使用「截取视频」截取目标片段"
                )
            if min(width, height) < 16 or max(width, height) > 8192 or width * height > 24_000_000:
                raise ValueError("视频尺寸过大或过小，请先缩小到常规分辨率")
            raw_frames = max(1, round(duration * cls.FPS))
            frames = min(cls.MAX_FRAMES, raw_frames) if clamp_frames else raw_frames
            return VideoInfo(
                width,
                height,
                duration,
                any(s["codec_type"] == "audio" for s in data["streams"]),
                frames,
                cls.align_frames(min(frames, cls.MAX_FRAMES)),
            )
        except (KeyError, StopIteration, TypeError, OverflowError, ZeroDivisionError) as exc:
            raise ValueError("视频信息不完整，请上传有效 MP4") from exc

    @classmethod
    def prepare(cls, source: Path, destination: Path) -> VideoInfo:
        info = cls.inspect(source)
        out_w, out_h = cls.target_size(info.width, info.height)
        duration = info.frame_count / cls.FPS
        with destination.open("xb"):
            pass
        filters = (
            f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},setsar=1,fps={cls.FPS},"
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
            ) != (out_w, out_h):
                raise ValueError("视频预处理帧数或尺寸不符")
            return VideoInfo(
                out_w, out_h, duration, info.has_audio, info.frame_count, info.sample_frames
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
            raise ValueError("动作迁移视频预处理失败，请确认视频可解码且 ffmpeg 可用") from exc
