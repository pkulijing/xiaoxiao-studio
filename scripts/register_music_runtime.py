"""核验官方音乐权重并注册隔离HeartMuLa worker；不下载、不覆盖无关配置。"""

import argparse
import hashlib
import json
import os
from pathlib import Path

from minimax.repo_paths import main_checkout

OWNER = "minimax-local-music"


def verify(root, manifest, engine):
    results = []
    for item in manifest[engine]:
        path = root / "models" / item["local_path"]
        if path.stat().st_size != item["size"]:
            raise ValueError(f"权重大小不符：{path}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != item["sha256"]:
            raise ValueError(f"权重SHA-256不符：{path}")
        results.append({"path": item["local_path"], "sha256": digest, "size": item["size"]})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", choices=["minimax3", "yue2", "heartmula3"])
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()
    code = Path(__file__).resolve().parents[1]
    root = main_checkout(code)
    folder = root / "third_party/music"
    folder.mkdir(exist_ok=True)
    manifest = json.loads((code / "configs/music_comparison/model_files.json").read_text())
    if args.verify:
        files = verify(root, manifest, args.verify)
        (folder / f"{args.verify}-verified.json").write_text(json.dumps(files, indent=2) + "\n")
        print(
            json.dumps(
                {
                    "engine": args.verify,
                    "verified_files": len(files),
                    "bytes": sum(item["size"] for item in files),
                }
            )
        )
    if not args.register:
        return
    runtime_path = folder / "runtime.json"
    old = json.loads(runtime_path.read_text()) if runtime_path.exists() else {}
    if old and old.get("_managed_by") != OWNER:
        raise ValueError("拒绝覆盖归属不明的音乐运行配置")
    worker = code / "scripts/music_heartmula_worker.py"
    python = root / "third_party/heartlib/.venv/bin/python"
    source = code / "configs/comfy_nodes/minimax_music/__init__.py"
    if not all(path.is_file() for path in (worker, python, source)) or not os.access(
        python, os.X_OK
    ):
        raise FileNotFoundError("HeartMuLa运行资源缺失")
    node = root / "third_party/ComfyUI/custom_nodes/MinimaxMusic/__init__.py"
    node.parent.mkdir(exist_ok=True)
    if node.is_symlink() or node.exists():
        if not node.is_symlink() or os.readlink(node) not in {
            str(source),
            old.get("_bridge_source"),
        }:
            raise ValueError("拒绝覆盖其他ComfyUI节点")
        if os.readlink(node) != str(source):
            temporary = node.with_name("__init__.py.new")
            temporary.symlink_to(source)
            temporary.replace(node)
    else:
        node.symlink_to(source)
    ready = (folder / "heartmula3-verified.json").is_file()
    runtime = {
        "_managed_by": OWNER,
        "_bridge_source": str(source),
        "heartmula3": {
            "ready": ready,
            "python": str(python),
            "worker": str(worker),
            "model_root": str(root / "models/HeartMuLa"),
            "cwd": str(root / "third_party/heartlib"),
        },
    }
    temporary = runtime_path.with_suffix(".json.new")
    temporary.write_text(json.dumps(runtime, indent=2) + "\n")
    temporary.replace(runtime_path)
    print(json.dumps({"registered": True, "heartmula_ready": ready}))


if __name__ == "__main__":
    main()
