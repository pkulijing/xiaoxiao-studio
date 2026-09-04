#!/usr/bin/env python3
"""对人像生成链路跑对照实验（ComfyUI 需已通过 scripts/run_comfyui.sh 启动）。

    uv run python scripts/probe_portrait.py speed
    uv run python scripts/probe_portrait.py area --fractions 0.6,0.7,0.8,0.9,1.0
    uv run python scripts/probe_portrait.py once --prompt "..." --aspect 16:9 --deliver-i2v

`speed` 与 `area` 的默认 prompt 是**全身构图**——半身构图看不到腿，而人体比例失真
正是在腿上最明显。
"""

import argparse
import sys

from minimax.comfy_client import ComfyClient
from minimax.portrait_edit import I2V_DELIVER_SIZE, LANDSCAPE_16_9, PORTRAIT_2_3, PORTRAIT_3_4
from minimax.portrait_probe import PortraitProbe, RepeatedSubmission

_FULL_BODY = (
    "The man is jogging on a park path in full sportswear, full body shot from "
    "head to toe, both legs clearly visible, natural running stride."
)

_ASPECTS = {"3:4": PORTRAIT_3_4, "2:3": PORTRAIT_2_3, "16:9": LANDSCAPE_16_9}


def main() -> int:
    parser = argparse.ArgumentParser(description="人像生成对照实验")
    parser.add_argument("experiment", choices=["speed", "area", "once"])
    parser.add_argument("--image", default="liudehua.jpg", help="ComfyUI input/ 下的人像")
    parser.add_argument("--prompt", default=_FULL_BODY)
    parser.add_argument("--aspect", default="3:4", choices=sorted(_ASPECTS))
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--fractions",
        default="0.6,0.7,0.8,0.9,1.0",
        help="area 实验扫的面积倍数（以 1024² 为单位），逗号分隔",
    )
    parser.add_argument("--deliver-i2v", action="store_true", help="出图后缩到 1024×576 以接 I2V")
    parser.add_argument("--slow", action="store_true", help="用 40 步而非 Lightning 4 步")
    parser.add_argument("--url", default="http://127.0.0.1:8188")
    args = parser.parse_args()

    probe = PortraitProbe(image=args.image, client=ComfyClient(base_url=args.url))
    common = {"aspect_ratio": _ASPECTS[args.aspect], "seed": args.seed}
    if args.deliver_i2v:
        common["deliver_size"] = I2V_DELIVER_SIZE

    print(f"输入 {args.image}   画幅 {args.aspect}   seed {args.seed}")
    print(f"prompt: {args.prompt}\n")

    try:
        if args.experiment == "speed":
            probe.speed(prompt=args.prompt, **common)
        elif args.experiment == "area":
            fractions = tuple(float(x) for x in args.fractions.split(","))
            probe.area_sweep(prompt=args.prompt, fractions=fractions, fast=not args.slow, **common)
        else:
            probe.run("once", prompt=args.prompt, fast=not args.slow, **common)
    except RepeatedSubmission as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1

    for r in probe.results:
        print(f"  {r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
