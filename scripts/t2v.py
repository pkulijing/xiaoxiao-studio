#!/usr/bin/env python3
"""向本地 ComfyUI 提交一次 MiniMax H3 文生视频任务。

用法（ComfyUI 需已通过 scripts/run_comfyui.sh 启动）：

    uv run python scripts/t2v.py "a cat playing piano on a rainy street"
    uv run python scripts/t2v.py "..." --seconds 5 --width 1344 --height 768
"""

import argparse
import sys
import time
from pathlib import Path

from minimax.comfy_client import ComfyClient
from minimax.h3_workflow import H3TextToVideo, align_length, align_size


def main() -> int:
    parser = argparse.ArgumentParser(description="MiniMax H3 文生视频")
    parser.add_argument("prompt", help="文本提示词")
    parser.add_argument("--unet", default=H3TextToVideo.unet_name, help="扩散模型权重文件名")
    parser.add_argument("--clip", default=H3TextToVideo.clip_name, help="文本编码器权重文件名")
    parser.add_argument("--width", type=int, default=864)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--seconds", type=float, default=2.0, help="时长（秒）")
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--url", default="http://127.0.0.1:8188")
    args = parser.parse_args()

    spec = H3TextToVideo(
        prompt=args.prompt,
        unet_name=args.unet,
        clip_name=args.clip,
        width=args.width,
        height=args.height,
        seconds=args.seconds,
        steps=args.steps,
        seed=args.seed,
    )

    print(f">> 提示词  : {args.prompt}")
    print(f">> 分辨率  : {align_size(args.width)} x {align_size(args.height)}")
    print(f">> 帧数    : {align_length(args.seconds, spec.fps)} @ {spec.fps} fps")
    print(f">> 扩散模型: {args.unet}")
    print(f">> 文本编码: {args.clip}")

    client = ComfyClient(args.url)
    started = time.time()
    prompt_id = client.submit(spec.build())
    print(f">> 已提交  : {prompt_id}，等待生成…")

    try:
        record = client.wait(prompt_id)
    except KeyboardInterrupt:
        # 不发 interrupt 的话，服务端会把这一轮采样跑完、整块显存继续被占；
        # 用户以为已经停了，改小参数重跑反而排在后面或撞上 OOM。
        print("\n>> 已中断，正在请求 ComfyUI 取消该任务…", file=sys.stderr)
        client.interrupt(prompt_id)
        return 130
    elapsed = time.time() - started

    videos = client.collect_videos(record)
    if not videos:
        print("!! 执行完成但没有产出视频文件", file=sys.stderr)
        return 1

    print(f">> 耗时    : {elapsed:.1f}s")
    out_dir = Path(__file__).resolve().parent.parent / "third_party/ComfyUI/output"
    for name in videos:
        path = out_dir / name
        # ComfyUI 的输出目录可由 --output-directory 改写（run_comfyui.sh 原样透传
        # 所有参数），此处的推断路径未必成立 —— 不存在时只报文件名，别给假路径。
        print(
            f">> 产出    : {path}"
            if path.exists()
            else f">> 产出    : {name}（相对 ComfyUI 输出目录）"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
