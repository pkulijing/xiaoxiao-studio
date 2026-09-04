#!/usr/bin/env python3
"""把 ComfyUI 产出的一批图拼成网格，供一眼比对。

    uv run python scripts/contact_sheet.py 'rate4_*' -o /tmp/sheet.png --cols 5
    uv run python scripts/contact_sheet.py 'area_*' 'bucket_*' -o /tmp/sheet.png

位置参数是相对 ComfyUI output/ 的 glob（可给多个，按给定顺序拼接）；
也可以直接给绝对路径。
"""

import argparse
import sys
from pathlib import Path

from minimax.contact_sheet import build_contact_sheet
from minimax.repo_paths import comfy_output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="拼接对照图")
    parser.add_argument("patterns", nargs="+", help="相对 ComfyUI output/ 的 glob，或绝对路径")
    parser.add_argument("-o", "--out", required=True, help="输出文件")
    parser.add_argument("--cols", type=int, default=5)
    parser.add_argument("--cell", type=int, default=260)
    parser.add_argument("--source", default=None, help="图片所在目录，默认 ComfyUI 的 output/")
    parser.add_argument("--no-label", action="store_true")
    args = parser.parse_args()

    # worktree 里 third_party/ 是空的（gitignore），ComfyUI 产物在主 checkout。
    source = Path(args.source) if args.source else comfy_output_dir()

    paths: list[Path] = []
    for pattern in args.patterns:
        p = Path(pattern)
        if p.is_absolute():
            paths.append(p)
        else:
            paths.extend(sorted(source.glob(pattern)))

    if not paths:
        print(f"错误：{args.patterns} 在 {source} 下没匹配到任何文件", file=sys.stderr)
        return 1

    out = build_contact_sheet(
        paths, args.out, cols=args.cols, cell=args.cell, label=not args.no_label
    )
    print(f"{len(paths)} 张 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
