#!/usr/bin/env python3
"""CPU-only recheck of file ends, avoiding word cuts at chunk boundaries."""

import os

os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import json
import math
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from run_extended_cpu_asr import energy_statistics
from scipy.signal import resample_poly
from transformers import WhisperForConditionalGeneration, WhisperProcessor

root = Path(__file__).resolve().parents[1]
model_root = Path("/home/jing/Developer/minimax/models/audio/asr/whisper-base")
torch.set_num_threads(4)
processor = WhisperProcessor.from_pretrained(model_root, local_files_only=True)
model = (
    WhisperForConditionalGeneration.from_pretrained(model_root, local_files_only=True)
    .to("cpu")
    .eval()
)
records = []
for relative in [
    "results/breeze2/breeze-zh-long-40s.wav",
    "results/ming3/comparison/zh-long/output.wav",
    "results/ming3/comparison/zh-male-calm/output.wav",
]:
    audio, rate = sf.read(root / relative, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    divisor = math.gcd(rate, 16000)
    audio = resample_poly(audio, 16000 // divisor, rate // divisor).astype(np.float32)
    excerpt = audio[-8 * 16000 :]
    features = processor(
        excerpt, sampling_rate=16000, return_tensors="pt", return_attention_mask=True
    )
    with torch.inference_mode():
        tokens = model.generate(
            input_features=features.input_features,
            attention_mask=features.attention_mask,
            language="zh",
            task="transcribe",
            num_beams=1,
            do_sample=False,
            max_new_tokens=192,
        )
    records.append(
        {
            "audio": relative,
            "start": max(0, len(audio) / 16000 - 8),
            "end": len(audio) / 16000,
            "transcript": processor.batch_decode(tokens, skip_special_tokens=True)[0],
            "energy": energy_statistics(excerpt, 16000),
        }
    )
(root / "asr/tail-checks.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n")
print(json.dumps(records, ensure_ascii=False, indent=2))
