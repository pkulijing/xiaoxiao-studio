"""本轮同素材对照：准备输入，串行运行 H3 / SoulX，保留全部样片。"""

import argparse
import json
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from minimax.comfy_client import ComfyClient  # noqa: E402
from minimax.lip_sync import LipSyncRunner  # noqa: E402
from minimax.repo_paths import main_checkout  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prepare", "h3", "soulx"])
    args = parser.parse_args()
    assets = Path(__file__).resolve().parent
    main_root = main_checkout(ROOT)
    source = main_root / "docs/19-人物图片语音对口型/assets/input"
    inputs = assets / "input"
    inputs.mkdir(exist_ok=True)
    if args.phase == "prepare":
        with Image.open(source / "portrait-square.png") as image:
            image.convert("RGB").save(inputs / "close.png")
        with Image.open(
            main_root / "docs/21-对口型保留输入画幅/assets/input/generated-portrait.jpg"
        ) as image:
            image.resize((576, 1024), Image.Resampling.LANCZOS).save(inputs / "upper.png")
        with wave.open(str(source / "speech-ming.wav"), "rb") as wav:
            params = wav.getparams()
            speech = wav.readframes(wav.getnframes())
        with wave.open(str(inputs / "long-pause.wav"), "wb") as wav:
            wav.setparams(params)
            silence = b"\0" * (2 * params.framerate * params.nchannels * params.sampwidth)
            wav.writeframes(speech + silence + speech)
        return
    cases = [
        ("close", inputs / "close.png", source / "speech-ming.wav", 512, 512),
        ("upper", inputs / "upper.png", source / "speech-ming.wav", 576, 1024),
        ("long", inputs / "close.png", inputs / "long-pause.wav", 512, 512),
    ]
    if args.phase == "h3":
        for name, image, audio, width, height in cases:
            for seed in [42, 43] if name != "long" else [42]:
                output = assets / "results" / f"h3-{name}-seed{seed}"
                if output.exists():
                    print(f"保留已有实验，不覆盖：{output}", flush=True)
                    continue
                prompt = (
                    "A woman speaks in Chinese in sync with the supplied speech. "
                    "Natural lip movements, blinking and expressive head movements. "
                    "The camera stays fixed. Keep her identity, clothes, background and lighting consistent."
                )
                if name == "upper":
                    prompt += (
                        " While explaining, she gently raises one hand from her lap to chest level "
                        "with an open palm, then lowers it naturally. Realistic fingers and anatomy."
                    )
                argv = [
                    sys.executable,
                    str(ROOT / "scripts/h3_talking.py"),
                    "--image",
                    str(image),
                    "--audio",
                    str(audio),
                    "--output",
                    str(output),
                    "--width",
                    str(width),
                    "--height",
                    str(height),
                    "--seed",
                    str(seed),
                    "--prompt",
                    prompt,
                ]
                print(f"开始 {name}, H3 seed={seed}", flush=True)
                subprocess.run(argv, check=True, cwd=ROOT)
        return
    app = main_root / "third_party/SoulX-FlashHead"
    runner = LipSyncRunner(app, app / ".venv/bin/python", timeout=1200)
    try:
        for name, image, audio, _width, _height in cases:
            for suffix in ["first", "warm"] if name != "long" else ["warm"]:
                output = assets / "results" / f"soulx-{name}-{suffix}"
                if output.exists():
                    raise FileExistsError(output)
                queue = ComfyClient()._request("/queue")
                if queue.get("queue_running") or queue.get("queue_pending"):
                    raise RuntimeError("ComfyUI 忙碌，停止基准，不干扰既有任务")
                samples, stop = [], threading.Event()

                def sample(samples=samples, stop=stop):
                    while not stop.is_set():
                        try:
                            used = subprocess.check_output(
                                [
                                    "nvidia-smi",
                                    "--query-gpu=memory.used",
                                    "--format=csv,noheader,nounits",
                                ],
                                text=True,
                                timeout=5,
                            )
                            samples.append([time.monotonic(), int(used.splitlines()[0])])
                        except (OSError, ValueError, subprocess.SubprocessError):
                            pass
                        stop.wait(0.5)

                thread = threading.Thread(target=sample, daemon=True)
                thread.start()
                started = time.monotonic()
                print(f"开始 {name}, SoulX {suffix}", flush=True)
                try:
                    result = runner.run(image, audio, output)
                finally:
                    stop.set()
                    thread.join(timeout=6)
                metrics = {
                    "elapsed_seconds": time.monotonic() - started,
                    "gpu_total_used_peak_mib": max((s[1] for s in samples), default=None),
                    "gpu_sampling_interval_seconds": 0.5,
                    "gpu_samples": samples,
                    "output": str(result),
                }
                (output / "benchmark.json").write_text(json.dumps(metrics, indent=2))
                print(
                    json.dumps({k: v for k, v in metrics.items() if k != "gpu_samples"}), flush=True
                )
    finally:
        runner.close()


if __name__ == "__main__":
    main()
