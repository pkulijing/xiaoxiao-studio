"""H3 口播共用的完整画幅布局、原声配回与媒体校验。"""

import json
import math
import subprocess
from fractions import Fraction
from pathlib import Path

from minimax.h3_talking_workflow import H3_TALKING_MAX_SECONDS
from minimax.h3_workflow import align_length
from minimax.lip_sync_geometry import LipSyncGeometry
from minimax.media_probe import MediaProbe


class H3TalkingMedia:
    @staticmethod
    def geometry(width, height):
        base = LipSyncGeometry.from_size(width, height)
        w, h = base.output_size
        cw, ch = ((v + 31) // 32 * 32 for v in (w, h))
        left, top = (cw - w) // 4 * 2, (ch - h) // 4 * 2
        return LipSyncGeometry(
            base.source_size, base.output_size, (cw, ch), (left, top, left + w, top + h)
        )

    @staticmethod
    def probe(path):
        try:
            info = json.loads(
                subprocess.check_output(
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
                    timeout=10,
                )
            )
            if (
                not isinstance(info, dict)
                or not isinstance(info.get("streams"), list)
                or not isinstance(info.get("format"), dict)
            ):
                raise ValueError("视频媒体信息格式无效")
            return info
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise ValueError("视频媒体信息无法读取，请检查文件与 ffprobe") from exc

    @classmethod
    def finish(cls, raw, audio, destination, geometry, seconds):
        raw, audio, destination = map(Path, (raw, audio, destination))
        if destination.exists():
            raise FileExistsError(destination)
        if not math.isfinite(seconds) or not 0 < seconds <= H3_TALKING_MAX_SECONDS:
            raise ValueError(f"H3 语音最长 {H3_TALKING_MAX_SECONDS} 秒")
        info = cls.probe(raw)
        video = next(
            (s for s in info["streams"] if isinstance(s, dict) and s.get("codec_type") == "video"),
            None,
        )
        if not video or (video.get("width"), video.get("height")) != geometry.canvas_size:
            raise ValueError("H3 原始视频尺寸与模型画布不符")
        try:
            duration = float(video.get("duration") or info["format"]["duration"])
            if (
                video.get("codec_name") != "h264"
                or Fraction(video["r_frame_rate"]) != 24
                or not math.isfinite(duration)
                or duration < seconds - 1 / 24
                or duration > align_length(seconds) / 24 + 0.05
            ):
                raise ValueError("H3 原始视频帧率、编码或时长不符")
        except (KeyError, TypeError, ZeroDivisionError, ValueError, OverflowError) as exc:
            raise ValueError("H3 原始视频帧率、编码或时长不符") from exc
        options = []
        if geometry.needs_crop:
            left, top, _, _ = geometry.crop_box
            w, h = geometry.output_size
            options = ["-vf", f"crop={w}:{h}:{left}:{top},setsar=1"]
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
                    "-i",
                    str(raw),
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(audio),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-t",
                    str(seconds),
                    *options,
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
                    str(destination),
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
            w, h, result_seconds = MediaProbe.video(
                destination, min_duration=0.001, max_duration=H3_TALKING_MAX_SECONDS + 0.05
            )
            if (w, h) != geometry.output_size or abs(result_seconds - seconds) > 1 / 24 + 0.001:
                raise ValueError("H3 成片尺寸或时长不符")
        except subprocess.SubprocessError as exc:
            destination.unlink(missing_ok=True)
            raise ValueError("H3 视频编码失败或超时") from exc
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        return destination
