"""固定音频流的原生Lite吞吐探针；不代表LLM/TTS端到端实时性能。"""

import argparse
import json
import os
import subprocess
import sys
import time
import wave
from collections import deque
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=12)
    args = parser.parse_args()
    app = args.root / "third_party/SoulX-FlashHead"
    args.output.mkdir(parents=True, exist_ok=True)
    os.chdir(app)
    sys.path[:0] = [str(app), str(Path(__file__).resolve().parents[3] / "src")]
    import imageio
    import librosa
    import numpy as np
    import torch
    from flash_head.inference import (
        get_audio_embedding,
        get_base_data,
        get_infer_params,
        get_pipeline,
        run_pipeline,
    )

    from minimax.gpu_readiness import comfy_request, ensure_gpu_ready

    ensure_gpu_ready(
        lambda: torch.cuda.mem_get_info()[0],
        lambda: comfy_request("/queue"),
        lambda: comfy_request("/free", {"unload_models": True, "free_memory": True}),
    )
    torch.cuda.reset_peak_memory_stats()
    started = time.perf_counter()
    models = args.root / "models/SoulX-FlashHead-1_3B"
    pipeline = get_pipeline(1, str(models), "lite", str(models / "wav2vec2-base-960h"))
    torch.cuda.synchronize()
    loaded = time.perf_counter()
    get_base_data(pipeline, str(args.image), 42, False)
    torch.cuda.synchronize()
    prepared = time.perf_counter()
    params = get_infer_params()
    rate, fps = params["sample_rate"], params["tgt_fps"]
    frames = params["frame_num"] - params["motion_frames_num"]
    size = frames * rate // fps
    audio, _ = librosa.load(args.audio, sr=rate, mono=True)
    samples = int(args.seconds * rate)
    audio = np.tile(audio, int(np.ceil(samples / len(audio))))[:samples]
    audio = np.pad(audio, (0, -len(audio) % size))
    cache = deque(
        [0.0] * (rate * params["cached_audio_duration"]),
        maxlen=rate * params["cached_audio_duration"],
    )
    end = params["cached_audio_duration"] * fps
    report = {
        "model": "lite",
        "source_is_repeated_for_throughput_probe": True,
        "load_seconds": loaded - started,
        "prepare_seconds": prepared - loaded,
        "fps": fps,
        "frames_per_chunk": frames,
        "chunks": [],
    }
    for index, samples in enumerate(audio.reshape(-1, size)):
        before = time.perf_counter()
        cache.extend(samples.tolist())
        embedding = get_audio_embedding(pipeline, np.asarray(cache), end - params["frame_num"], end)
        video = run_pipeline(pipeline, embedding)[params["motion_frames_num"] :]
        array = video.to("cpu", dtype=torch.uint8).numpy()
        torch.cuda.synchronize()
        inferred = time.perf_counter()
        stem = args.output / f"chunk-{index:03}"
        wav = stem.with_suffix(".wav")
        with wave.open(str(wav), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(rate)
            stream.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        raw = stem.with_name(stem.name + "-silent.mp4")
        with imageio.get_writer(
            str(raw), fps=fps, codec="libx264", ffmpeg_params=["-bf", "0", "-pix_fmt", "yuv420p"]
        ) as writer:
            for frame in array:
                writer.append_data(frame)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-i",
                str(raw),
                "-i",
                str(wav),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-t",
                str(frames / fps),
                "-movflags",
                "+faststart",
                str(stem.with_suffix(".mp4")),
            ],
            check=True,
        )
        raw.unlink()
        record = {
            "index": index,
            "seconds": frames / fps,
            "inference_seconds": inferred - before,
            "with_export_seconds": time.perf_counter() - before,
            "ready_after_seconds": time.perf_counter() - started,
        }
        report["chunks"].append(record)
        report["peak_allocated_bytes"] = torch.cuda.max_memory_allocated()
        (args.output / "metrics.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(record), flush=True)


if __name__ == "__main__":
    main()
