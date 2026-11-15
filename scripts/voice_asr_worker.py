"""常驻离线CPU Whisper，接收有界16kHz PCM WAV请求。"""

import argparse
import array
import json
import os
import sys
import traceback
import wave
from pathlib import Path


def read_pcm(path):
    with wave.open(str(path), "rb") as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (
            1,
            2,
            16000,
        ) or not 4800 <= stream.getnframes() <= 320000:
            raise ValueError("语音须为0.3～20秒的16kHz单声道PCM16")
        data = stream.readframes(stream.getnframes())
        if len(data) != stream.getnframes() * 2:
            raise ValueError("语音PCM不完整")
    return data


class WhisperEngine:
    def __init__(self, root):
        import numpy as np
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        torch.set_num_threads(4)
        torch.set_num_interop_threads(1)
        self.np, self.torch = np, torch
        model = root / "models/audio/asr/whisper-base"
        self.processor = WhisperProcessor.from_pretrained(model, local_files_only=True)
        self.model = (
            WhisperForConditionalGeneration.from_pretrained(model, local_files_only=True)
            .to("cpu")
            .eval()
        )

    def transcribe(self, path):
        pcm = read_pcm(path)
        samples = array.array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        if max(abs(value) for value in samples) < 8:
            return ""
        audio = self.np.frombuffer(pcm, dtype="<i2").astype(self.np.float32) / 32768
        inputs = self.processor(
            audio, sampling_rate=16000, return_tensors="pt", return_attention_mask=True
        )
        with self.torch.inference_mode():
            tokens = self.model.generate(
                input_features=inputs.input_features,
                attention_mask=inputs.attention_mask,
                task="transcribe",
                num_beams=1,
                do_sample=False,
                max_new_tokens=440,
            )
        return self.processor.batch_decode(tokens, skip_special_tokens=True)[0].strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    os.environ.update(CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def emit(event):
        protocol.write(json.dumps(event, ensure_ascii=False) + "\n")

    engine = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if engine is None:
                if request.get("action") != "init":
                    raise ValueError("请先初始化识别模型")
                engine = WhisperEngine(args.root)
                emit({"event": "initialized"})
            elif request.get("action") == "transcribe":
                emit({"event": "transcript", "text": engine.transcribe(Path(request["path"]))})
            else:
                raise ValueError("不支持的识别操作")
            emit({"event": "done"})
        except Exception as error:
            traceback.print_exc(file=sys.stderr)
            emit({"event": "error", "message": str(error)[:500]})
            break
    protocol.close()


if __name__ == "__main__":
    main()
