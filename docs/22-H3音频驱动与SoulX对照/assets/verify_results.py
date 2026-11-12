"""独立检查本轮所有成片的媒体契约和原声相关性，不把音轨一致视为口型评分。"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from minimax.repo_paths import main_checkout  # noqa: E402


def pcm(path):
    data = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "f32le",
            "-",
        ]
    )
    return np.frombuffer(data, dtype="<f4")


def main():
    assets = Path(__file__).resolve().parent
    speech = main_checkout(ROOT) / "docs/19-人物图片语音对口型/assets/input/speech-ming.wav"
    reports = []
    for folder in sorted((assets / "results").iterdir()):
        if not folder.name.startswith(("h3-", "soulx-")):
            continue
        video = folder / "video.mp4"
        source = assets / "input/long-pause.wav" if "long" in folder.name else speech
        expected = 9.8 if "long" in folder.name else 3.9
        dimensions = (576, 1024) if "upper" in folder.name else (512, 512)
        info = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(video),
                ]
            )
        )
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        a = next(s for s in info["streams"] if s["codec_type"] == "audio")
        assert (v["width"], v["height"]) == dimensions
        assert abs(float(v["duration"]) - expected) <= 0.05
        assert abs(float(a["duration"]) - expected) <= 0.05
        original, decoded = pcm(source), pcm(video)
        length = min(len(original), len(decoded))
        correlation = float(np.corrcoef(original[:length], decoded[:length])[0, 1])
        assert correlation > 0.99
        with video.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        report = {
            "name": folder.name,
            "sha256": sha,
            "media": info,
            "source_audio_correlation": correlation,
            "compared_audio_samples_16khz": length,
        }
        if "long" in folder.name:
            pause_rms = float(np.sqrt(np.mean(decoded[70400:86400] ** 2)))
            assert pause_rms < 0.0001
            report["pause_rms_4_4_to_5_4_seconds"] = pause_rms
        reports.append(report)
    assert len(reports) == 10, f"预期 5 H3 + 5 SoulX 成片，实际 {len(reports)}"
    (assets / "verification.json").write_text(json.dumps(reports, indent=2))
    print(json.dumps([{k: v for k, v in r.items() if k != "media"} for r in reports], indent=2))


if __name__ == "__main__":
    main()
