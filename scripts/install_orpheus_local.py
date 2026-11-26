#!/usr/bin/env python3
"""为已安装的首选 Orpheus 节点部署本地适配；不下载依赖或权重。"""

import argparse
import hashlib
import json
import shutil
import subprocess

# 支持从当前树运行，运行依赖仍属于 ComfyUI。
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from minimax.orpheus import NODE_REVISION, local_paths, model_paths


def install(project_root, code_root):
    node = project_root / "third_party/ComfyUI/custom_nodes/ComfyUI-Orpheus-TTS"
    revision = subprocess.check_output(
        ["git", "-C", str(node), "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != NODE_REVISION:
        raise ValueError(f"节点版本不同，请先核对补丁兼容性：{revision}")
    model, codec = model_paths(project_root)
    local_paths(str(model), str(codec))
    original = (
        subprocess.check_output(["git", "-C", str(node), "show", "HEAD:tts_nodes.py"])
        .decode()
        .replace("\r\n", "\n")
    )
    block = original[
        original.index("    # Download nltk data") : original.index("    IMPORTS_SUCCESSFUL")
    ]
    patched = original.replace(block, "")
    patched += "\nfrom ._minimax_adapter import adapt_nodes\nNODE_CLASS_MAPPINGS = adapt_nodes(OrpheusModelLoader, OrpheusGenerate)\n"
    target = node / "tts_nodes.py"
    # 不覆盖来源不明的上游修改；仅允许原文或本脚本的幂等结果。
    if target.read_text() not in (original, patched):
        raise ValueError(f"节点包含未知修改，请先核对：{target}")
    initializer = (
        subprocess.check_output(["git", "-C", str(node), "show", "HEAD:__init__.py"])
        .decode()
        .replace("\r\n", "\n")
    )
    start = initializer.index("# Try to set up Hugging Face authentication")
    end = initializer.index('"""', start)
    local_initializer = initializer[:start] + initializer[end:]
    if (node / "__init__.py").read_text() not in (initializer, local_initializer):
        raise ValueError("节点 __init__.py 包含未知修改")
    requirements = (
        subprocess.check_output(["git", "-C", str(node), "show", "HEAD:requirements.txt"])
        .decode()
        .replace("\r\n", "\n")
    )
    compatible_requirements = requirements.replace("snac==0.1.0", "snac==1.2.1")
    if (node / "requirements.txt").read_text() not in (requirements, compatible_requirements):
        raise ValueError("节点 requirements.txt 包含未知修改")
    source = code_root / "configs/comfy_nodes/orpheus_local.py"
    helper = code_root / "src/minimax/orpheus.py"
    config_path = node / ".minimax-local.json"
    previous = json.loads(config_path.read_text()) if config_path.exists() else {}
    artifacts = [
        (source, "_minimax_adapter.py", "adapter_sha256"),
        (helper, "_minimax_orpheus.py", "helper_sha256"),
    ]
    for origin, name, key in artifacts:
        content = origin.read_bytes()
        destination = node / name
        if destination.exists():
            current = hashlib.sha256(destination.read_bytes()).hexdigest()
            if current != previous.get(key) and destination.read_bytes() != content:
                raise ValueError(f"本地适配包含未知修改：{destination}")
    shutil.copyfile(source, node / "_minimax_adapter.py")
    shutil.copyfile(helper, node / "_minimax_orpheus.py")
    (node / "requirements.txt").write_text(compatible_requirements)
    target.write_text(patched)
    (node / "__init__.py").write_text(local_initializer)
    config = {
        "upstream_revision": revision,
        "model_path": str(model),
        "snac_path": str(codec),
        "adapter_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "helper_sha256": hashlib.sha256(helper.read_bytes()).hexdigest(),
    }
    (node / ".minimax-local.json").write_text(json.dumps(config, indent=2) + "\n")
    return config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--code-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(json.dumps(install(args.project_root.resolve(), args.code_root.resolve()), indent=2))
