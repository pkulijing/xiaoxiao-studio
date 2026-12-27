#!/usr/bin/env python3
"""VoxCPM2 (2B, 48 kHz) standalone TTS worker with 4-mode routing and safe chunking."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
import wave
from pathlib import Path

TTS_MAX_SECONDS = 3600
SENTENCE_END = re.compile(r"[。！？!?；;\n]|\.(?=\s|$)")
CLAUSE_END = re.compile(r"[，,、：:]")


def split_segments(text: str) -> list[str]:
    remaining = text.strip()
    if not remaining:
        return []
    # Keep short/medium text as a single call; split long text on natural punctuation.
    cjk_count = sum(1 for ch in remaining if "\u4e00" <= ch <= "\u9fff")
    budget = 160 if cjk_count * 2 >= len(remaining) else 360
    if len(remaining) <= budget:
        return [remaining]
    segments: list[str] = []
    minimum = max(1, int(budget * 0.6))
    maximum = int(budget * 1.2)
    while remaining:
        if len(remaining) <= maximum:
            segments.append(remaining)
            break
        boundary = None
        for pattern in (SENTENCE_END, CLAUSE_END):
            ends = [m.end() for m in pattern.finditer(remaining) if m.end() <= maximum]
            if ends:
                boundary = next((end for end in ends if end >= minimum), ends[-1])
                break
        if boundary is None:
            space = remaining.rfind(" ", minimum, maximum)
            boundary = space + 1 if space > 0 else budget
        part = remaining[:boundary].strip()
        if part:
            segments.append(part)
        remaining = remaining[boundary:].lstrip()
    return segments


def _select_mode(reference: str | None, reference_text: str, instruct: str) -> str:
    if reference and instruct:
        return "controllable_clone"
    if reference and reference_text:
        return "ultimate_clone"
    if reference:
        return "basic_clone"
    return "voice_design"


def run(request: dict, *, model_factory=None) -> dict:
    output = Path(request["output"])
    metadata = Path(request["metadata_output"])
    for path in (output, metadata):
        if path.exists():
            raise FileExistsError(f"语音输出已存在：{path}")
    text = request.get("text", "").strip()
    if not text or len(text) > 8000:
        raise ValueError("请提供 1～8000 字符的台词")
    reference = request.get("reference") or None
    reference_text = (request.get("reference_text") or "").strip()
    instruct = (request.get("instruct") or "").strip()
    if not reference and not instruct:
        raise ValueError("声音设计需要音色描述或参考音频")
    if reference is not None and not Path(reference).is_file():
        raise FileNotFoundError(f"参考音频不存在：{reference}")

    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    max_seconds = TTS_MAX_SECONDS
    try:
        from minimax.audio_workflow import TTS_MAX_SECONDS as workflow_max_seconds

        max_seconds = workflow_max_seconds
    except ImportError:
        pass

    import numpy as np

    torch = None
    cuda = False
    if model_factory is None:
        import torch as _torch
        from voxcpm import VoxCPM

        torch = _torch
        cuda = torch.cuda.is_available()

        def model_factory(model_root: str):
            return VoxCPM.from_pretrained(model_root, load_denoiser=False, optimize=False)

    seed = int(request.get("seed", 42))
    if torch is not None:
        torch.manual_seed(seed)
        if cuda:
            torch.cuda.manual_seed_all(seed)
            torch.cuda.reset_peak_memory_stats()

    started = time.monotonic()
    model = model_factory(str(request["model_root"]))
    rate = int(model.tts_model.sample_rate)
    mode = _select_mode(reference, reference_text, instruct)
    parts = split_segments(text)
    segments_meta: list[dict] = []
    frames = 0
    output.parent.mkdir(parents=True, exist_ok=True)
    metadata.parent.mkdir(parents=True, exist_ok=True)

    with (
        tempfile.TemporaryDirectory(prefix="voxcpm-anchor-", dir=output.parent) as scratch,
        output.open("xb") as file,
        wave.open(file, "wb") as stream,
    ):
        stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        anchor_path: str | None = None
        for index, part in enumerate(parts):
            if torch is not None:
                torch.manual_seed(seed + index)
                if cuda:
                    torch.cuda.manual_seed_all(seed + index)
            kwargs: dict = {
                "cfg_value": 2.0,
                "inference_timesteps": 10,
            }
            if mode == "controllable_clone":
                kwargs["reference_wav_path"] = reference
                kwargs["text"] = f"({instruct}){part}"
            elif mode == "ultimate_clone":
                kwargs["reference_wav_path"] = reference
                kwargs["prompt_wav_path"] = reference
                kwargs["prompt_text"] = reference_text
                kwargs["text"] = part
            elif mode == "basic_clone":
                kwargs["reference_wav_path"] = reference
                kwargs["text"] = part
            else:
                kwargs["text"] = f"({instruct}){part}"
                if anchor_path is not None:
                    kwargs["reference_wav_path"] = anchor_path

            seg_started = time.monotonic()
            wav = model.generate(**kwargs)
            seg_elapsed = time.monotonic() - seg_started
            arr = np.asarray(wav, dtype=np.float32).reshape(-1)
            if not arr.size or not np.isfinite(arr).all():
                raise ValueError("VoxCPM2 输出了无效音频")
            frames += arr.size
            if frames / rate > max_seconds + 0.1:
                raise ValueError("语音超过 60 分钟，请缩短台词后重试")
            pcm = (np.clip(arr, -1.0, 1.0) * 32767).astype("<i2").tobytes()
            stream.writeframes(pcm)
            if mode == "voice_design" and index == 0 and len(parts) > 1:
                anchor_path = str(Path(scratch) / "anchor.wav")
                with wave.open(anchor_path, "wb") as handle:
                    handle.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                    handle.writeframes(pcm)
            segments_meta.append(
                {
                    "index": index,
                    "characters": len(part),
                    "seconds": round(arr.size / rate, 3),
                    "elapsed_seconds": round(seg_elapsed, 3),
                    "anchored": mode == "voice_design" and index > 0,
                }
            )

    result = {
        "model": "voxcpm2",
        "mode": mode,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "duration": round(frames / rate, 3),
        "sample_rate": rate,
        "seed": seed,
        "cfg_value": 2.0,
        "inference_timesteps": 10,
        "peak_allocated_mib": round(torch.cuda.max_memory_allocated() / 1024**2, 1)
        if cuda and torch is not None
        else None,
        "peak_reserved_mib": round(torch.cuda.max_memory_reserved() / 1024**2, 1)
        if cuda and torch is not None
        else None,
        "segments": segments_meta,
    }
    with metadata.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="VoxCPM2 standalone TTS worker")
    parser.add_argument("--request", required=True, help="Path to request JSON")
    args = parser.parse_args()
    request = json.loads(Path(args.request).read_text(encoding="utf-8"))
    run(request)


if __name__ == "__main__":
    main()
