"""官方HeartMuLa独立推理；原生生成与解码，直接保存PCM16。"""

import argparse
import json
import os
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    args = parser.parse_args()
    request = json.loads(args.request.read_text())
    # 仅关闭JIT编译，不改变采样、模型精度或原生解码。
    os.environ["TORCHDYNAMO_DISABLE"] = "1"
    import numpy as np
    import soundfile as sf
    import torch
    from heartlib import HeartMuLaGenPipeline

    torch.manual_seed(request["seed"])
    torch.cuda.manual_seed_all(request["seed"])
    folder = args.request.parent
    lyrics, tags = folder / "lyrics.txt", folder / "tags.txt"
    lyrics.write_text(request["text"])
    tags.write_text(request["caption"])
    started = time.monotonic()
    pipe = HeartMuLaGenPipeline.from_pretrained(
        request["model_root"],
        device=torch.device("cuda"),
        dtype={"mula": torch.bfloat16, "codec": torch.float32},
        version="3B",
        lazy_load=True,
    )
    with torch.inference_mode():
        inputs = pipe.preprocess({"lyrics": str(lyrics), "tags": str(tags)}, cfg_scale=1.5)
        outputs = pipe._forward(
            inputs,
            max_audio_length_ms=request["seconds"] * 1000,
            temperature=1.0,
            topk=50,
            cfg_scale=1.5,
        )
        waveform = pipe.codec.detokenize(outputs["frames"].to(pipe.codec_device))
        values = waveform.float().cpu().numpy().T
        pipe._unload()
    if (
        values.ndim != 2
        or values.shape[1] != 2
        or not np.isfinite(values).all()
        or np.max(np.abs(values)) < 1e-5
    ):
        raise RuntimeError("HeartMuLa未生成有效立体声音频")
    if Path(request["output"]).exists():
        raise FileExistsError("拒绝覆盖已有输出")
    sf.write(request["output"], values, 48000, subtype="PCM_16")
    metadata = {
        "model": "HeartMuLa-oss-3B-happy-new-year",
        "codec": "HeartCodec-oss-20260123",
        "sample_rate": 48000,
        "duration": len(values) / 48000,
        "elapsed_seconds": time.monotonic() - started,
        "mula_dtype": "bfloat16",
        "codec_dtype": "float32",
        "seed": request["seed"],
        "cfg_scale": 1.5,
        "temperature": 1.0,
        "topk": 50,
        "raw_peak": float(np.max(np.abs(values))),
        "compile": False,
    }
    Path(request["metadata_output"]).write_text(json.dumps(metadata, indent=2))
    print(json.dumps(metadata))


if __name__ == "__main__":
    main()
