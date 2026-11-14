"""用现有原生 H3 验证两段尾帧续接，不安装控制插件或更换权重。"""

import json
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from minimax.comfy_client import ComfyClient  # noqa: E402
from minimax.mobile_workflows import MobileWorkflows  # noqa: E402
from minimax.repo_paths import main_checkout  # noqa: E402


def main():
    main_root = main_checkout(ROOT)
    client = ComfyClient(timeout=60, max_poll_failures=20)
    database = main_root / ".mobile-data/mobile.sqlite3"
    if database.is_file():
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            active = connection.execute(
                "SELECT count(*) FROM jobs WHERE status IN ('submitting','queued','running','unknown')"
            ).fetchone()[0]
        if active:
            raise RuntimeError("主站存在活动或待核对任务，停止实验")
    token = UUID(sys.argv[1]).hex if len(sys.argv) > 1 else uuid4().hex
    output = Path(__file__).parent / "results" / token
    output.mkdir(parents=True, exist_ok=len(sys.argv) > 1)
    comfy = main_root / "third_party/ComfyUI"
    incoming = comfy / "input" / "h3_long_probe" / token
    incoming.mkdir(parents=True, exist_ok=len(sys.argv) > 1)
    source = main_root / "docs/19-人物图片语音对口型/assets/input/portrait-square.png"
    if not (incoming / "image.png").exists():
        shutil.copy2(source, incoming / "image.png")
    image = f"h3_long_probe/{token}/image.png"
    results = []
    prompt_id = None
    try:
        for index in range(2):
            queue = client._request("/queue")
            if queue.get("queue_running") or queue.get("queue_pending"):
                raise RuntimeError("ComfyUI 已有任务，停止续接实验，不打断其他生成")
            graph = MobileWorkflows(ROOT).build(
                "i2v",
                prompt=(
                    "A woman looks at the camera and slowly turns her head slightly to her right. "
                    "A calm natural expression with subtle blinking. Locked camera, "
                    "preserve the person's identity, red hair, clothing, lighting and background."
                ),
                seed=42 + index,
                target=image,
                target_size=(512, 512),
                seconds=5,
                prefix=f"h3_long_probe/{token}/segment-{index}",
            )
            graph["tail"] = {
                "class_type": "ImageFromBatch",
                "inputs": {"image": ["trim_frames", 0], "batch_index": 119, "length": 1},
            }
            graph["save_tail"] = {
                "class_type": "SaveImage",
                "inputs": {
                    "images": ["tail", 0],
                    "filename_prefix": f"h3_long_probe/{token}/tail-{index}",
                },
            }
            history_path = output / f"history-{index}.json"
            task_path = output / f"task-{index}.json"
            if history_path.is_file():
                record = json.loads(history_path.read_text())
                prompt_id = json.loads(task_path.read_text())["prompt_id"]
                timestamps = [
                    entry[1]["timestamp"]
                    for entry in record["status"]["messages"]
                    if "timestamp" in entry[1]
                ]
                elapsed = (max(timestamps) - min(timestamps)) / 1000 if timestamps else None
            else:
                (output / f"graph-{index}.json").write_text(json.dumps(graph, indent=2))
                started = time.monotonic()
                if task_path.is_file():
                    prompt_id = json.loads(task_path.read_text())["prompt_id"]
                else:
                    prompt_id = client.submit(graph)
                    task_path.write_text(json.dumps({"prompt_id": prompt_id}))
                print(f"segment={index}, prompt_id={prompt_id}", flush=True)
                record = client.wait(prompt_id, poll_interval=2, timeout=1800)
                elapsed = time.monotonic() - started
                history_path.write_text(json.dumps(record, indent=2))
            videos = [path for path in client.collect_videos(record) if path.endswith(".mp4")]
            if len(videos) != 1:
                raise RuntimeError(f"预期唯一视频，实际 {videos}")
            shutil.copy2(comfy / "output" / videos[0], output / f"segment-{index}.mp4")
            tail = record["outputs"]["save_tail"]["images"]
            if len(tail) != 1 or tail[0]["type"] != "output":
                raise RuntimeError("续接尾帧无效")
            image = f"{tail[0]['subfolder']}/{tail[0]['filename']} [output]"
            shutil.copy2(
                comfy / "output" / tail[0]["subfolder"] / tail[0]["filename"],
                output / f"tail-{index}.png",
            )
            results.append({"index": index, "prompt_id": prompt_id, "elapsed_seconds": elapsed})
            print(json.dumps(results[-1]), flush=True)
        (output / "concat.txt").write_text("file 'segment-0.mp4'\nfile 'segment-1.mp4'\n")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(output / "concat.txt"),
                "-c",
                "copy",
                str(output / "combined.mp4"),
            ],
            check=True,
            timeout=30,
        )
        print(output, flush=True)
    except KeyboardInterrupt:
        if prompt_id:
            client.interrupt(prompt_id)
        raise
    finally:
        (output / "metrics.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
