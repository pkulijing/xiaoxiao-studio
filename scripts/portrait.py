#!/usr/bin/env python3
"""给一张人像照片和一句指令，生成这个人做某事的照片。

（ComfyUI 需已通过 scripts/run_comfyui.sh 启动，人像放在 ComfyUI 的 input/ 下。）

    uv run python scripts/portrait.py liudehua.jpg "在厨房里颠勺，火焰升起"
    uv run python scripts/portrait.py liudehua.jpg "走在纽约街头" --count 4
    uv run python scripts/portrait.py liudehua.jpg "在公园慢跑" --aspect 16:9 --deliver-i2v

`--count` 一次出多张（各用不同 seed）。全身构图偶尔会出现腿部比例失真，多出几张挑一张
是最省事的兜底；单张耗时约 5 s，出 4 张也比 40 步的一张快得多。
"""

import argparse
import sys

from minimax.comfy_client import ComfyClient
from minimax.portrait_edit import (
    DEFAULT_PROPORTION_GUARD,
    I2V_DELIVER_SIZE,
    LANDSCAPE_16_9,
    PORTRAIT_2_3,
    PORTRAIT_3_4,
)
from minimax.portrait_probe import PortraitProbe, RepeatedSubmission

_ASPECTS = {"3:4": PORTRAIT_3_4, "2:3": PORTRAIT_2_3, "16:9": LANDSCAPE_16_9}


def main() -> int:
    parser = argparse.ArgumentParser(description="人像一致性生图")
    parser.add_argument("image", help="ComfyUI input/ 下的人像文件名")
    parser.add_argument("prompt", help="这个人在做什么")
    parser.add_argument("--aspect", default="3:4", choices=sorted(_ASPECTS))
    parser.add_argument("--count", type=int, default=1, help="出几张（各用不同 seed）")
    parser.add_argument("--seed", type=int, default=42, help="起始 seed")
    parser.add_argument(
        "--slow", action="store_true", help="用 40 步而非 Lightning 4 步（慢约 11 倍）"
    )
    parser.add_argument(
        "--no-guard",
        action="store_true",
        help="关掉比例约束词。它压制腿部比例失真，代价是构图趋于保守",
    )
    parser.add_argument("--deliver-i2v", action="store_true", help="出图后缩到 1024×576 以接 I2V")
    parser.add_argument("--prefix", default="portrait", help="输出文件名前缀")
    parser.add_argument("--url", default="http://127.0.0.1:8188")
    args = parser.parse_args()

    # 日常出图撞上服务端缓存只是省了时间，图还是那张图；对照实验才需要严格模式。
    probe = PortraitProbe(
        image=args.image, client=ComfyClient(base_url=args.url), strict_cache=False
    )
    kwargs = {
        "aspect_ratio": _ASPECTS[args.aspect],
        "fast": not args.slow,
        "proportion_guard": None if args.no_guard else DEFAULT_PROPORTION_GUARD,
    }
    if args.deliver_i2v:
        kwargs["deliver_size"] = I2V_DELIVER_SIZE

    for i in range(args.count):
        try:
            r = probe.run(
                f"{args.prefix}_{args.seed + i}", prompt=args.prompt, seed=args.seed + i, **kwargs
            )
        except RepeatedSubmission as e:
            # 宽松模式下服务端缓存不会走到这里；剩下的是同一次调用内参数完全重复。
            print(f"  跳过 seed {args.seed + i}：{e}", file=sys.stderr)
            continue
        print(f"  {r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
