#!/usr/bin/env python3
"""按 JSON 样本清单串行调用已注册语音模型，结果目录须不存在。"""

import argparse
import json
import re
from pathlib import Path

from minimax.audio_runtime import AudioRunner
from minimax.audio_workflow import runtime_file


def run_samples(runner, model, samples, output):
    ids = [item.get("id") for item in samples]
    if (
        not ids
        or any(not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", key) for key in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("样本 id 必须非空、唯一，且仅含字母数字下划线或连字符")
    output.mkdir(parents=True, exist_ok=False)
    index = []
    for sample in samples:
        folder = output / sample["id"]
        folder.mkdir()
        request = {key: value for key, value in sample.items() if key != "id"}
        runner.run(model, request, folder)
        index.append({"id": sample["id"], "audio": f"{sample['id']}/output.wav"})
        (output / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2))
        print(f"完成：{sample['id']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    data = json.loads(args.manifest.read_text())
    runtime = args.runtime or runtime_file(Path(__file__).resolve().parents[1])
    run_samples(AudioRunner(runtime), data["model"], data["samples"], args.output_dir)


if __name__ == "__main__":
    main()
