"""使用固定本地 Whisper-base 识别参考音，不接收文字提示。"""

import argparse
import json
import os
import subprocess
from pathlib import Path

os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-root", required=True, type=Path)
    parser.add_argument("--audio", required=True, type=Path)
    args = parser.parse_args()
    import numpy as np
    import torch
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    decoded = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(args.audio),
            "-map",
            "0:a:0",
            "-t",
            "91",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "f32le",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    audio = np.frombuffer(decoded.stdout, dtype="<f4").copy()
    if not 4800 <= len(audio) <= 90 * 16000 or not np.isfinite(audio).all():
        raise ValueError("参考音须为 0.3～90 秒的有效音频")
    if np.max(np.abs(audio)) < 0.0002:
        raise ValueError("参考音为静音或音量过低")
    processor = WhisperProcessor.from_pretrained(args.model_root, local_files_only=True)
    model = (
        WhisperForConditionalGeneration.from_pretrained(
            args.model_root,
            local_files_only=True,
        )
        .to("cpu")
        .eval()
    )
    texts = []
    # 显式分段避免特征提取器默认只保留前 30 秒。
    for start in range(0, len(audio), 30 * 16000):
        segment = audio[start : start + 30 * 16000]
        features = processor(
            segment, sampling_rate=16000, return_tensors="pt", return_attention_mask=True
        )
        with torch.inference_mode():
            tokens = model.generate(
                input_features=features.input_features,
                attention_mask=features.attention_mask,
                task="transcribe",
                num_beams=1,
                do_sample=False,
                max_new_tokens=440,
            )
        text = processor.batch_decode(tokens, skip_special_tokens=True)[0].strip()
        if text:
            texts.append(text)
    text = " ".join(texts).strip()
    if not text:
        raise ValueError("没有识别到有效文字")
    print(json.dumps({"text": text}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
