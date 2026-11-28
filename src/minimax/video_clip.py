"""裁剪视频到独立输入素材，仅持久保留用户选择的片段。"""

import math
import os
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from minimax.audio_source_routes import SourceTooLargeError
from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia


class VideoClip:
    MAX_BYTES = SegmentedHeadSwapMedia.MAX_BYTES

    def __init__(self, service):
        self.service = service

    def create(self, start, end, *, stream=None, filename=None, source_id=None):
        if (stream is None) == (source_id is None):
            raise ValueError("请选择一个视频文件或已有视频素材")
        if not all(math.isfinite(v) for v in (start, end)) or not 0 <= start < end:
            raise ValueError("截取时间须满足 0 ≤ 开始时间 < 结束时间")
        if end - start < 1 / 24 - 1e-9:
            raise ValueError("截取片段至少须包含一帧（1/24 秒）")
        service = self.service
        relative = f"{uuid4()}.mp4"
        destination = service._path({"kind": "input", "path": relative})
        published = False
        try:
            with tempfile.TemporaryDirectory(
                prefix=".video-clip-", dir=destination.parent
            ) as folder:
                source = Path(folder) / "source.mp4"
                if source_id is not None:
                    with service.lock:
                        row = service._file(source_id)
                        if row["media_type"] != "video/mp4":
                            raise ValueError("请选择 MP4 视频素材")
                        # 固定本次读取的 inode，删除素材也不会令正在裁剪的输入消失。
                        os.link(service.file_path(source_id), source)
                        filename = row["name"]
                else:
                    if Path(filename or "").suffix.lower() != ".mp4":
                        raise ValueError("请上传 MP4 视频")
                    total = 0
                    with source.open("xb") as output:
                        while chunk := stream.read(1024 * 1024):
                            total += len(chunk)
                            if total > self.MAX_BYTES:
                                raise SourceTooLargeError("原视频超过 200 MiB 上限")
                            output.write(chunk)
                info = SegmentedHeadSwapMedia.inspect(source)
                if end > info.duration + 1e-6:
                    raise ValueError("结束时间不能超过原视频时长")
                first = round(start * 24)
                last = min(info.frame_count, round(end * 24))
                frames = last - first
                if frames < 1:
                    raise ValueError("截取片段至少须包含一帧（1/24 秒）")
                stage = Path(folder) / "clip.mp4"
                self._clip(source, stage, info, first, frames)
                clipped = SegmentedHeadSwapMedia.inspect(stage)
                if clipped.frame_count != frames or clipped.has_audio != info.has_audio:
                    raise ValueError("裁剪后的视频帧数或音轨不符")
                if stage.stat().st_size > self.MAX_BYTES:
                    raise SourceTooLargeError("截取结果超过 200 MiB，请缩短片段或降低原视频码率")
                os.link(stage, destination)
                published = True
            name = Path((filename or "视频.mp4").replace("\\", "/")).stem
            name = "".join(c for c in name if c.isprintable()).strip()[:220]
            with service.lock:
                result = service._register(
                    "input",
                    relative,
                    clipped.width,
                    clipped.height,
                    "video/mp4",
                    frames / 24,
                    display_name=f"{name}-截取.mp4",
                )
            return {**result, "clip_start": first / 24, "clip_end": last / 24}
        except BaseException:
            if published:
                destination.unlink(missing_ok=True)
            raise

    @staticmethod
    def _clip(source, destination, info, first, frames):
        seconds = frames / 24
        # ffmpeg 自动应用 Display Matrix；显式还原显示像素比例后移除方向元数据。
        width, height = (math.ceil(side / 2) * 2 for side in (info.width, info.height))
        filters = (
            f"fps=24,tpad=stop_mode=clone:stop_duration=1,"
            f"trim=start_frame={first}:end_frame={first + frames},setpts=PTS-STARTPTS,"
            f"scale={width}:{height},setsar=1"
        )
        args = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-vf",
            filters,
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
                f"aresample=44100:async=1:first_pts=0,atrim=start={first / 24}:end={(first + frames) / 24},asetpts=PTS-STARTPTS,apad,atrim=duration={seconds}",
                "-c:a",
                "aac",
                "-ar",
                "44100",
            ]
        else:
            args += ["-an"]
        args += [
            "-t",
            str(seconds),
            "-map_metadata",
            "-1",
            "-movflags",
            "+faststart",
            str(destination),
        ]
        try:
            subprocess.run(
                args, capture_output=True, check=True, timeout=max(120, info.duration * 2)
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("视频截取失败，请确认视频可解码且 ffmpeg 可用") from exc
