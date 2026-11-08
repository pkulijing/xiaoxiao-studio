#!/usr/bin/env python3
"""Inspect long and additional TTS audio with segmented CPU ASR and signal energy."""

import os

os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import argparse
import hashlib
import json
import math
import time
from pathlib import Path


def energy_statistics(audio, rate):
    import numpy as np

    hop = int(rate * 0.02)
    padded = np.pad(audio, (0, (-len(audio)) % hop))
    rms = np.sqrt(np.mean(padded.reshape(-1, hop).astype(np.float64) ** 2, axis=1))
    low = rms < 10 ** (-45 / 20)
    intervals, start = [], None
    for index, silent in enumerate(np.append(low, False)):
        if silent and start is None:
            start = index
        elif not silent and start is not None:
            if (index - start) * 0.02 >= 0.5:
                intervals.append(
                    {"start": start * 0.02, "end": min(index * 0.02, len(audio) / rate)}
                )
            start = None
    return {
        "frame_seconds": 0.02,
        "low_energy_fraction_dbfs": {
            str(threshold): float(np.mean(rms < 10 ** (threshold / 20)))
            for threshold in [-50, -45, -40]
        },
        "low_energy_intervals_at_minus45dbfs": intervals,
        "longest_low_energy_seconds": max(
            (item["end"] - item["start"] for item in intervals), default=0
        ),
        "peak": float(np.max(np.abs(audio))),
        "rms": float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))),
        "warning": "Energy thresholding is not speech VAD; quiet speech and unvoiced sounds can be low-energy.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root", required=True, type=Path)
    parser.add_argument("--assets-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--request", action="append", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--chunk-seconds", type=int, default=20)
    args = parser.parse_args()
    import numpy as np
    import soundfile as sf
    import torch
    import transformers
    from scipy.signal import resample_poly
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    processor = WhisperProcessor.from_pretrained(args.model_root, local_files_only=True)
    model = (
        WhisperForConditionalGeneration.from_pretrained(args.model_root, local_files_only=True)
        .to("cpu")
        .eval()
    )
    model.generation_config.forced_decoder_ids = None
    requests = sorted((args.assets_root / "results/ming3/comparison").glob("*/request.json"))
    requests += [
        args.assets_root / f"results/breeze2/breeze-zh-long-{suffix}.request.json"
        for suffix in ["calm", "final"]
    ]
    if args.request:
        requests = [path.resolve() for path in args.request]
    records = {
        "asr": "openai/whisper-base",
        "revision": "e37978b90ca9030d5170a5c07aadb050351a65bb",
        "device": "cpu",
        "torch": torch.__version__,
        "transformers": transformers.__version__,
        "chunk_seconds": args.chunk_seconds,
        "overlap_seconds": 0,
        "text_prompt": None,
        "samples": [],
    }
    destination = args.output or args.assets_root / "asr/extended-transcripts.json"
    for request_path in requests:
        request = json.loads(request_path.read_text())
        output = Path(request["output"])
        language = "en" if request["language"] == "English" else "zh"
        audio, sr = sf.read(output, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        if sr != 16000:
            divisor = math.gcd(sr, 16000)
            audio = resample_poly(audio, 16000 // divisor, sr // divisor).astype(np.float32)
        started = time.perf_counter()
        record = {
            "request": str(request_path.relative_to(args.assets_root)),
            "audio": str(output.relative_to(args.assets_root)),
            "audio_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "duration_seconds": len(audio) / 16000,
            "expected_text": request["text"],
            "language": language,
            "energy": energy_statistics(audio, 16000),
            "segments": [],
        }
        for offset in range(0, len(audio), args.chunk_seconds * 16000):
            chunk = audio[offset : offset + args.chunk_seconds * 16000]
            features = processor(
                chunk, sampling_rate=16000, return_tensors="pt", return_attention_mask=True
            )
            with torch.inference_mode():
                tokens = model.generate(
                    input_features=features.input_features,
                    attention_mask=features.attention_mask,
                    language=language,
                    task="transcribe",
                    num_beams=1,
                    do_sample=False,
                    max_new_tokens=192,
                )
            text = processor.batch_decode(tokens, skip_special_tokens=True)[0].strip()
            segment = {
                "start": offset / 16000,
                "end": (offset + len(chunk)) / 16000,
                "transcript": text,
                "token_count": tokens.shape[-1],
                "token_limit_reached": tokens.shape[-1] >= 192,
                "energy": energy_statistics(chunk, 16000),
            }
            record["segments"].append(segment)
            print(json.dumps({"audio": record["audio"], **segment}, ensure_ascii=False), flush=True)
        record["elapsed_seconds"] = time.perf_counter() - started
        records["samples"].append(record)
        destination.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
