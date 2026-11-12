#!/usr/bin/env python3
"""用已有 H3 和原生 ComfyUI 节点生成音频驱动口播片段。"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from minimax.comfy_client import ComfyClient  # noqa: E402
from minimax.h3_talking_workflow import H3TalkingWorkflow  # noqa: E402
from minimax.repo_paths import main_checkout  # noqa: E402


def probe(path):
    return json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ]
        )
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--audio", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--width", type=int, default=512)
    parser.add_argument("--height", type=int, default=512)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--prompt", default=H3TalkingWorkflow.prompt)
    args = parser.parse_args(argv)
    for path in (args.image, args.audio):
        if not path.is_file():
            parser.error(f"输入文件不存在：{path}")
    audio_info = probe(args.audio)
    seconds = float(audio_info["format"]["duration"])
    if not any(s["codec_type"] == "audio" for s in audio_info["streams"]):
        parser.error("输入没有音轨")
    client = ComfyClient(timeout=60, max_poll_failures=20)
    queue = client._request("/queue")
    if queue.get("queue_running") or queue.get("queue_pending"):
        parser.error("ComfyUI 存在活动或排队任务，请等空闲后运行")
    token = uuid.uuid4().hex
    workflow = H3TalkingWorkflow(
        image=f"h3_talking/{token}/image{args.image.suffix}",
        audio=f"h3_talking/{token}/audio{args.audio.suffix}",
        seconds=seconds,
        width=args.width,
        height=args.height,
        seed=args.seed,
        steps=args.steps,
        prompt=args.prompt,
        filename_prefix=f"video/h3_talking/{token}",
    ).build()
    # 所有输出使用全新目录；不覆盖用户输入或此前实验。
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    comfy = main_checkout(ROOT) / "third_party/ComfyUI"
    incoming = comfy / "input/h3_talking" / token
    incoming.mkdir(parents=True, exist_ok=False)
    shutil.copy2(args.image, incoming / f"image{args.image.suffix}")
    shutil.copy2(args.audio, incoming / f"audio{args.audio.suffix}")
    (output / "workflow.json").write_text(json.dumps(workflow, indent=2), encoding="utf-8")
    with args.image.open("rb") as image_file, args.audio.open("rb") as audio_file:
        image_hash = hashlib.file_digest(image_file, "sha256").hexdigest()
        audio_hash = hashlib.file_digest(audio_file, "sha256").hexdigest()
    metadata = {
        "state": "submitting",
        "seconds": seconds,
        "seed": args.seed,
        "width": args.width,
        "height": args.height,
        "steps": args.steps,
        "image_sha256": image_hash,
        "audio_sha256": audio_hash,
        "system": client._request("/system_stats"),
    }
    samples = []
    stop = threading.Event()
    started = time.monotonic()

    def monitor():
        while not stop.is_set():
            try:
                value = subprocess.check_output(
                    [
                        "nvidia-smi",
                        "--query-gpu=memory.used",
                        "--format=csv,noheader,nounits",
                    ],
                    text=True,
                    timeout=5,
                )
                samples.append([round(time.monotonic() - started, 3), int(value.splitlines()[0])])
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            stop.wait(0.5)

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    prompt_id = None
    try:
        prompt_id = client.submit(workflow)
        metadata.update(state="running", prompt_id=prompt_id)
        (output / "metadata.json").write_text(json.dumps(metadata, indent=2))
        print(f"prompt_id={prompt_id}", flush=True)
        record = client.wait(prompt_id, poll_interval=2, timeout=1800)
        metadata["generation_seconds"] = time.monotonic() - started
        (output / "history.json").write_text(json.dumps(record, indent=2))
        videos = client.collect_videos(record)
        if len(videos) != 1:
            raise RuntimeError(f"预期一份成片，实际：{videos}")
        raw = output / "raw.mp4"
        shutil.copy2(comfy / "output" / videos[0], raw)
        # H3 帧网格会向上补齐时长；B 帧流复制不能精确裁尾，使用一次高质量编码。
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-n",
                "-i",
                str(raw),
                "-i",
                str(args.audio),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-t",
                str(seconds),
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
                str(output / "video.mp4"),
            ],
            check=True,
        )
        info = probe(output / "video.mp4")
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        if (video["width"], video["height"]) != (args.width, args.height):
            raise RuntimeError("输出画幅与请求不符")
        if not any(s["codec_type"] == "audio" for s in info["streams"]):
            raise RuntimeError("输出缺少音频")
        if abs(float(video["duration"]) - seconds) > 1 / 24 + 0.001:
            raise RuntimeError("输出时长与语音不符")
        metadata.update(state="completed", media=info)
        print(output / "video.mp4", flush=True)
    except BaseException as error:
        if isinstance(error, KeyboardInterrupt) and prompt_id is not None:
            client.interrupt(prompt_id)
        metadata.update(state="failed", error=str(error))
        raise
    finally:
        stop.set()
        monitor_thread.join(timeout=6)
        metadata.update(
            elapsed_seconds=time.monotonic() - started,
            gpu_total_used_peak_mib=max((s[1] for s in samples), default=None),
            gpu_sampling_interval_seconds=0.5,
        )
        (output / "metadata.json").write_text(json.dumps(metadata, indent=2))
        (output / "gpu-memory.json").write_text(json.dumps(samples))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
