#!/usr/bin/env python3
"""Export and verify a consistent /data snapshot for ZSpace Z2Pro NAS deployment."""

import argparse
import json
import sys
from pathlib import Path

from minimax.nas_migration import export_nas_data, verify_export
from minimax.repo_paths import main_checkout


def main() -> int:
    parser = argparse.ArgumentParser(description="导出或校验 NAS /data 迁移快照")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--export", dest="export_dest", help="导出到指定的空目录")
    group.add_argument("--verify", dest="verify_dest", help="校验已导出目录的 SHA256 与 SQLite")
    parser.add_argument("--source-root", help="源主 checkout 路径（默认自动解析）")
    args = parser.parse_args()

    if args.verify_dest:
        result = verify_export(Path(args.verify_dest))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1

    root = Path(args.source_root) if args.source_root else main_checkout(Path(__file__).parent)
    manifest = export_nas_data(root, Path(args.export_dest))
    print(
        f"导出完成：共 {manifest['file_count']} 个文件，清单位于 {args.export_dest}/manifest.sha256.json"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
