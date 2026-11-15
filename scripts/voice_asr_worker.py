"""复用刀笔刀的本地Qwen3-ASR CPU运行时，接收有界16kHz PCM WAV。"""

import argparse
import array
import json
import os
import sys
import traceback
import wave
from importlib import import_module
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


def create_qwen_backend(root):
    native = import_module("daobidao.stt.qwen3.qwen3_asr")
    runner = import_module("daobidao.stt.qwen3._onnx_runner")
    tokenizer = import_module("daobidao.stt.qwen3._tokenizer")
    prompt = import_module("daobidao.stt.qwen3._prompt")
    feature = import_module("daobidao.stt.qwen3._feature")
    backend = native.Qwen3ASRSTT("0.6B")
    if not hasattr(backend, "_runner") or not hasattr(backend, "_tokenizer"):
        raise RuntimeError("刀笔刀Qwen接口已变化，请核对本地ASR环境")
    # 已核实daobidao 1.0.6：预置本地实例后load()直接返回，避免其下载路径。
    backend.cache_root = root
    backend._runner = runner.Qwen3ONNXRunner(
        root / "model_0.6B", providers=["CPUExecutionProvider"]
    )
    backend._tokenizer = tokenizer.Qwen3Tokenizer(root / "tokenizer")
    # 只适配本worker进程。Qwen官方force-language使用同一assistant前缀；
    # 不修改输入法进程或文件，也不复制它的特征提取与解码循环。
    native.build_prompt = lambda count: prompt.build_prompt(count) + "language Chinese<asr_text>"
    # 原生流式路径同样按实际音频长度提特征。通话已限制20秒，
    # 沿用原生length参数，避免每个短句都补齐30秒后再算encoder。
    native.pad_or_trim = lambda audio: feature.pad_or_trim(audio, length=len(audio))
    return backend


class QwenEngine:
    def __init__(self, root):
        self.backend = create_qwen_backend(root)

    def transcribe(self, path):
        pcm = read_pcm(path)
        samples = array.array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        if max(abs(value) for value in samples) < 8:
            return ""
        return self.backend.transcribe(path.read_bytes()).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--model-root", required=True, type=Path)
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
                engine = QwenEngine(args.model_root)
                emit(
                    {
                        "event": "initialized",
                        "model": "qwen3-asr-0.6b-onnx-int8",
                        "language": "Chinese",
                    }
                )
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
