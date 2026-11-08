"""将标准音频任务交给固定版本 Breeze 原生 eager CLI。"""

import argparse
import json
import runpy
import sys
import time
import wave
from contextlib import chdir
from pathlib import Path

SOURCE_COMMIT = "daa6cb2efe5471f09369229f322d20bb956cb3c3"
MODEL_REVISION = "3e28c5151381a722f1d8661b4118c298caa77aa4"


def build_command(request, source):
    output = Path(request["output"])
    if output.exists():
        raise FileExistsError(f"音频输出已存在：{output}")
    if not (source / "infer.py").is_file():
        raise FileNotFoundError(source / "infer.py")
    text = request.get("text", "").strip()
    if not text:
        raise ValueError("请提供要生成的台词")
    reference, transcript = request.get("reference"), request.get("reference_text", "").strip()
    if bool(reference) != bool(transcript):
        raise ValueError("参考音频与准确文字稿必须成对提供")
    instruction = request.get("instruct", "").strip()
    if not reference and not instruction:
        raise ValueError("声音设计需要音色描述")
    args = [
        sys.executable,
        str(source / "infer.py"),
        request["model_root"],
        "--text",
        text,
        "--output",
        str(output),
        "--seed",
        str(request.get("seed", 42)),
        "--cfg-scale",
        "4" if instruction else "1",
    ]
    if instruction:
        args.extend(["--instruction", instruction])
    if reference:
        args.extend(["--ref-audio", reference, "--ref-text", transcript])
    return args


def run(request):
    model_root = Path(request["model_root"]).resolve()
    source = model_root.parents[2] / "third_party/audio-breeze"
    args = build_command(request, source)
    metadata = Path(request["metadata_output"])
    if metadata.exists():
        raise FileExistsError(f"元数据输出已存在：{metadata}")
    started = time.monotonic()
    import torch

    cuda = torch.cuda.is_available()
    if cuda:
        torch.cuda.reset_peak_memory_stats()
    previous_args, previous_path = sys.argv, sys.path[:]
    try:
        sys.argv = args[1:]
        sys.path.insert(0, str(source))
        with chdir(source), torch.inference_mode():
            runpy.run_path(str(source / "infer.py"), run_name="__main__")
    finally:
        sys.argv = previous_args
        sys.path[:] = previous_path
    peak_allocated = torch.cuda.max_memory_allocated() / 1024**2 if cuda else None
    peak_reserved = torch.cuda.max_memory_reserved() / 1024**2 if cuda else None
    output = Path(request["output"])
    with wave.open(str(output), "rb") as handle:
        if handle.getsampwidth() != 2 or handle.getnchannels() != 1 or not handle.getnframes():
            raise ValueError("Breeze 未输出有效 PCM16 单声道音频")
        duration = handle.getnframes() / handle.getframerate()
        sample_rate = handle.getframerate()
    metadata.parent.mkdir(parents=True, exist_ok=True)
    with metadata.open("x") as stream:
        json.dump(
            {
                "model": "breeze2",
                "source_commit": SOURCE_COMMIT,
                "model_revision": MODEL_REVISION,
                "mode": "voice_direction"
                if request.get("reference") and request.get("instruct")
                else ("voice_clone" if request.get("reference") else "voice_design"),
                "elapsed_seconds": time.monotonic() - started,
                "duration": duration,
                "sample_rate": sample_rate,
                "seed": request.get("seed", 42),
                "execution": "eager",
                "peak_allocated_mib": peak_allocated,
                "peak_reserved_mib": peak_reserved,
                "cfg_scale": 4 if request.get("instruct") else 1,
            },
            stream,
            ensure_ascii=False,
            indent=2,
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True, type=Path)
    args = parser.parse_args()
    run(json.loads(args.request.read_text()))


if __name__ == "__main__":
    main()
