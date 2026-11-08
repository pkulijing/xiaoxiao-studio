#!/usr/bin/env python3
"""Independent content check with fixed local Whisper-base; CPU only, no text hints."""

import os

os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import argparse
import hashlib
import json
import runpy
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root", required=True, type=Path)
    parser.add_argument("--assets-root", type=Path, default=Path(__file__).resolve().parents[1])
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
    samples = [
        ("biden-source", "reference/biden-source.wav", "en"),
        ("biden-to-trump", "results/meanvc2/biden-to-trump.wav", "en"),
        ("biden-to-obama", "results/meanvc2/biden-to-obama.wav", "en"),
        ("biden-to-michelle", "results/meanvc2/biden-to-michelle.wav", "en"),
        ("ming-zh-warm", "results/ming3/zh-warm.wav", "zh"),
        ("breeze-design-en", "results/breeze2/breeze-design-en.wav", "en"),
        ("breeze-design-zh", "results/breeze2/breeze-design-zh.wav", "zh"),
    ]
    results = {
        "model": "openai/whisper-base",
        "revision": "e37978b90ca9030d5170a5c07aadb050351a65bb",
        "model_sha256": "07cadb9f25677c8d50df603e66a98fbd842cce45047139baeb16e6219a1e807b",
        "device": "cpu",
        "torch": torch.__version__,
        "transformers": transformers.__version__,
        "num_threads": 4,
        "num_beams": 1,
        "do_sample": False,
        "task": "transcribe",
        "text_prompt": None,
        "samples": [],
    }
    destination = args.assets_root / "asr/transcripts.json"
    for name, relative, language in samples:
        path = args.assets_root / relative
        started = time.perf_counter()
        audio, sr = sf.read(path, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        if sr != 16000:
            import math

            divisor = math.gcd(sr, 16000)
            audio = resample_poly(audio, 16000 // divisor, sr // divisor).astype(np.float32)
        features = processor(
            audio, sampling_rate=16000, return_tensors="pt", return_attention_mask=True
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
        result = {
            "id": name,
            "audio": relative,
            "audio_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "language": language,
            "duration_seconds": len(audio) / 16000,
            "transcript": text,
            "elapsed_seconds": time.perf_counter() - started,
        }
        results["samples"].append(result)
        destination.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(result, ensure_ascii=False), flush=True)
    runpy.run_path(str(Path(__file__).with_name("compare_transcripts.py")), run_name="__main__")


if __name__ == "__main__":
    main()
