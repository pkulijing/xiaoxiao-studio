"""为 Wan-Animate-2 长视频动作迁移划分重叠帧区间并统一回填原音轨。"""

import os
import subprocess
import tempfile
from pathlib import Path

from minimax.head_swap_media import VideoInfo
from minimax.motion_transfer_media import MotionTransferMedia
from minimax.segmented_head_swap_media import SegmentedHeadSwapMedia


class SegmentedMotionTransferMedia:
    MAX_BYTES = 200 * 1024**2
    MIN_SECONDS = MotionTransferMedia.MIN_SECONDS
    MAX_SECONDS = 60.001
    FPS = MotionTransferMedia.FPS
    FIRST_MAX_FRAMES = MotionTransferMedia.MAX_FRAMES
    CONT_MAX_FRAMES = MotionTransferMedia.MAX_FRAMES - 1
    MIN_TAIL_FRAMES = 20

    @classmethod
    def inspect(cls, path: Path) -> VideoInfo:
        return MotionTransferMedia.inspect(
            path,
            min_seconds=cls.MIN_SECONDS,
            max_seconds=cls.MAX_SECONDS,
            clamp_frames=False,
        )

    @classmethod
    def plan(cls, info: VideoInfo) -> list[dict]:
        frames = info.frame_count
        if type(frames) is not int or frames < 1:
            raise ValueError("视频至少须包含一帧")
        if frames <= cls.FIRST_MAX_FRAMES:
            counts = [frames]
        else:
            counts = [cls.FIRST_MAX_FRAMES]
            remaining = frames - cls.FIRST_MAX_FRAMES
            while remaining > 0:
                take = min(cls.CONT_MAX_FRAMES, remaining)
                counts.append(take)
                remaining -= take
            if counts[-1] < cls.MIN_TAIL_FRAMES:
                combined = counts[-2] + counts[-1]
                counts[-2] = combined // 2
                counts[-1] = combined - counts[-2]
        result = []
        start = 0
        for index, count in enumerate(counts):
            result.append(
                {
                    "index": index,
                    "start_frame": start,
                    "frames": count,
                    "overlap": 0 if index == 0 else 1,
                    "seconds": count / cls.FPS,
                }
            )
            start += count
        return result

    @classmethod
    def prepare(cls, source: Path, destination: Path, segment: dict) -> VideoInfo:
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        info = cls.inspect(source)
        index = segment.get("index")
        start = segment.get("start_frame")
        frames = segment.get("frames")
        overlap = segment.get("overlap")
        if (
            type(index) is not int
            or index < 0
            or overlap not in (0, 1)
            or (index == 0) != (overlap == 0)
            or type(start) is not int
            or type(frames) is not int
            or start < overlap
            or not 1 <= frames <= MotionTransferMedia.MAX_FRAMES - overlap
            or start + frames > info.frame_count
        ):
            raise ValueError("动作迁移分段帧范围无效")
        read_start = start - overlap
        read_frames = frames + overlap
        sample_frames = MotionTransferMedia.align_frames(read_frames)
        out_w, out_h = MotionTransferMedia.target_size(info.width, info.height)
        # 在统一 24fps 全局时间线上取帧（第 1 段起含 1 帧前置重叠），再补足模型要求的 4k+1 尾帧。
        filters = (
            f"fps={cls.FPS},tpad=stop_mode=clone:stop_duration=1,"
            f"trim=start_frame={read_start}:end_frame={read_start + read_frames},setpts=PTS-STARTPTS,"
            f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},setsar=1,"
            f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={sample_frames},setpts=PTS-STARTPTS"
        )
        try:
            with tempfile.TemporaryDirectory(
                prefix=".motion-transfer-", dir=destination.parent
            ) as work:
                stage = Path(work) / "prepared.mp4"
                SegmentedHeadSwapMedia._run(
                    [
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
                        "-frames:v",
                        str(sample_frames),
                        "-an",
                        "-c:v",
                        "libx264",
                        "-threads",
                        "2",
                        "-crf",
                        "18",
                        "-pix_fmt",
                        "yuv420p",
                        "-map_metadata",
                        "-1",
                        "-movflags",
                        "+faststart",
                        str(stage),
                    ]
                )
                SegmentedHeadSwapMedia._verify(stage, sample_frames, out_w, out_h, False)
                os.link(stage, destination)
            return VideoInfo(out_w, out_h, frames / cls.FPS, False, frames, sample_frames)
        except FileExistsError:
            raise
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            StopIteration,
            TypeError,
        ) as exc:
            raise ValueError("动作迁移分段预处理失败，请确认视频可解码且 ffmpeg 可用") from exc

    @classmethod
    def assemble(
        cls, paths: list[Path], source: Path, output: Path, frames: int, has_audio: bool
    ) -> None:
        SegmentedHeadSwapMedia.assemble(paths, source, output, frames, has_audio)
