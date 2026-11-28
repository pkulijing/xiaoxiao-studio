"""按统一帧时间线准备换头片段，并为完整成片回填一次原音轨。"""

import math
import os
import subprocess
import tempfile
from pathlib import Path

from minimax.head_swap_media import HeadSwapMedia, VideoInfo, read_video_metadata


class SegmentedHeadSwapMedia:
    MAX_BYTES = 200 * 1024**2

    @staticmethod
    def inspect(path: Path) -> VideoInfo:
        return HeadSwapMedia.inspect(path, min_seconds=1 / 24 - 1e-6, max_seconds=math.inf)

    @staticmethod
    def plan(info: VideoInfo) -> list[dict]:
        frames = info.frame_count
        if not isinstance(frames, int) or frames < 1:
            raise ValueError("视频至少须包含一帧")
        counts = [frames] if frames <= 192 else [120] * (frames // 120)
        if frames > 192 and frames % 120:
            tail = frames % 120
            if tail < 48:
                counts[-1] += tail
            else:
                counts.append(tail)
        result = []
        start = 0
        for index, count in enumerate(counts):
            result.append(
                {"index": index, "start_frame": start, "frames": count, "seconds": count / 24}
            )
            start += count
        return result

    @classmethod
    def prepare(cls, source: Path, destination: Path, segment: dict) -> VideoInfo:
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        info = cls.inspect(source)
        start, frames = segment["start_frame"], segment["frames"]
        if (
            type(start) is not int
            or type(frames) is not int
            or start < 0
            or not 1 <= frames <= 192
            or start + frames > info.frame_count
        ):
            raise ValueError("视频分段帧范围无效")
        scale = min(1.0, 1024 / max(info.width, info.height))
        width, height = (
            max(32, math.ceil(side * scale / 32) * 32) for side in (info.width, info.height)
        )
        content_width, content_height = (
            max(2, math.floor(side * scale / 2) * 2) for side in (info.width, info.height)
        )
        model_frames = max(48, frames)
        sample_frames = model_frames + (5 - model_frames % 17) % 17
        # 先在整段原片的 24fps 时间线上取帧，再独立补足模型要求的尾帧。
        filters = (
            f"fps=24,tpad=stop_mode=clone:stop_duration=1,"
            f"trim=start_frame={start}:end_frame={start + frames},setpts=PTS-STARTPTS,"
            f"scale={content_width}:{content_height},setsar=1,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
            f"tpad=stop_mode=clone:stop_duration=3,trim=end_frame={sample_frames}"
        )
        try:
            with tempfile.TemporaryDirectory(prefix=".head-swap-", dir=destination.parent) as work:
                stage = Path(work) / "prepared.mp4"
                cls._run(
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
                cls._verify(stage, sample_frames, width, height, False)
                # 同文件系统硬链接原子发布，目标若已存在则拒绝，不覆盖任何文件。
                os.link(stage, destination)
            return VideoInfo(width, height, frames / 24, False, frames, sample_frames)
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
            raise ValueError("视频分段预处理失败，请确认视频可解码且 ffmpeg 可用") from exc

    @classmethod
    def assemble(
        cls, paths: list[Path], source: Path, output: Path, frames: int, has_audio: bool
    ) -> None:
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        if not paths or type(frames) is not int or frames < 1:
            raise ValueError("成片片段或帧数无效")
        try:
            videos = [
                next(s for s in read_video_metadata(path)["streams"] if s["codec_type"] == "video")
                for path in paths
            ]
            width, height = int(videos[0]["width"]), int(videos[0]["height"])
            if sum(int(video["nb_frames"]) for video in videos) != frames or any(
                (int(video["width"]), int(video["height"])) != (width, height) for video in videos
            ):
                raise ValueError("片段总帧数或尺寸不符")
            with tempfile.TemporaryDirectory(prefix=".head-swap-", dir=output.parent) as work:
                stage = Path(work) / "complete.mp4"
                manifest = Path(work) / "segments.txt"
                # concat demuxer 的单引号转义与 shell 不同，需关闭引号再转义。
                manifest.write_text(
                    "".join(
                        "file '" + str(path.resolve()).replace("'", "'\\''") + "'\n"
                        for path in paths
                    ),
                    encoding="utf-8",
                )
                args = [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(manifest),
                ]
                if has_audio:
                    args += ["-protocol_whitelist", "file,pipe", "-i", str(source)]
                args += [
                    "-map",
                    "0:v:0",
                    "-vf",
                    f"fps=24,trim=end_frame={frames},setpts=PTS-STARTPTS",
                    "-frames:v",
                    str(frames),
                    "-c:v",
                    "libx264",
                    "-threads",
                    "2",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                ]
                if has_audio:
                    # first_pts=0 把音轨晚于视频起点的空白补成静音，不能先重置音频 PTS。
                    args += [
                        "-map",
                        "1:a:0",
                        "-af",
                        f"aresample=44100:async=1:first_pts=0,apad,atrim=duration={frames / 24},asetpts=N/SR/TB",
                        "-c:a",
                        "aac",
                        "-ar",
                        "44100",
                    ]
                else:
                    args += ["-an"]
                args += [
                    "-t",
                    str(frames / 24),
                    "-map_metadata",
                    "-1",
                    "-movflags",
                    "+faststart",
                    str(stage),
                ]
                cls._run(args)
                cls._verify(stage, frames, width, height, has_audio)
                os.link(stage, output)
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
            raise ValueError("视频合成失败，请确认片段及原音轨完整") from exc

    @staticmethod
    def _run(args: list[str]) -> None:
        duration = float(args[args.index("-t") + 1]) if "-t" in args else 0
        subprocess.run(args, capture_output=True, check=True, timeout=max(120, duration * 2))

    @staticmethod
    def _verify(path: Path, frames: int, width: int, height: int, audio: bool) -> None:
        streams = read_video_metadata(path)["streams"]
        video = next(s for s in streams if s["codec_type"] == "video")
        if (
            int(video["nb_frames"]) != frames
            or (int(video["width"]), int(video["height"])) != (width, height)
            or any(s["codec_type"] == "audio" for s in streams) is not audio
        ):
            raise ValueError("输出视频帧数、尺寸或音轨不符")
