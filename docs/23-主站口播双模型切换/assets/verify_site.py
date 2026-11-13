"""通过实际主站 API 上传、生成、刷新核对、下载并验证两个口播模型。"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from minimax.mobile_launcher import MobileLauncher  # noqa: E402
from minimax.repo_paths import main_checkout  # noqa: E402


def pcm(path):
    return np.frombuffer(
        subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(path),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "f32le",
                "-",
            ]
        ),
        dtype="<f4",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--production", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = main_checkout(ROOT)
    if args.production:
        config, _, port = MobileLauncher(ROOT, root).configuration()
        url, password = f"http://127.0.0.1:{port}", config.password
        image = root / "docs/21-对口型保留输入画幅/assets/input/generated-portrait.jpg"
    else:
        url, password = "http://127.0.0.1:8191", "round23-local-qa"
        image = root / "docs/19-人物图片语音对口型/assets/input/portrait-square.png"
    audio = root / "docs/19-人物图片语音对口型/assets/input/speech-ming.wav"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    reports = []
    with httpx.Client(base_url=url, trust_env=False, timeout=60) as client:
        response = client.post("/api/login", json={"password": password})
        response.raise_for_status()
        headers = {"x-csrf-token": response.json()["csrf_token"]}
        models = client.get("/api/lip-sync/models")
        models.raise_for_status()
        assert {m["id"] for m in models.json()["models"] if m["available"]} == {"soulx", "h3"}
        (output / "models.json").write_text(
            json.dumps(models.json(), ensure_ascii=False, indent=2) + "\n"
        )
        with image.open("rb") as stream:
            response = client.post(
                "/api/files",
                headers=headers,
                files={"file": ("round23-portrait" + image.suffix, stream)},
            )
        response.raise_for_status()
        picture = response.json()
        with audio.open("rb") as stream:
            response = client.post(
                "/api/audio/source",
                headers=headers,
                files={"file": ("round23-speech.wav", stream, "audio/wav")},
            )
        response.raise_for_status()
        sound = response.json()
        for model in ("soulx", "h3"):
            started = time.monotonic()
            payload = {
                "id": str(uuid4()),
                "workflow": "lip_sync",
                "lip_sync_model": model,
                "target_id": picture["id"],
                "reference_id": sound["id"],
                "seed": 42 if model == "h3" else None,
                "prompt": "讲解时自然抬手，保持镜头固定。" if model == "h3" else "",
            }
            (output / f"{model}-request.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            )
            response = client.post("/api/jobs", headers=headers, json=payload)
            response.raise_for_status()
            job = response.json()
            print(
                json.dumps({"model": model, "id": job["id"], "status": job["status"]}), flush=True
            )
            previous = None
            while time.monotonic() - started < 1200:
                response = client.get("/api/jobs/" + payload["id"])
                response.raise_for_status()
                job = response.json()
                (output / f"{model}-job.json").write_text(
                    json.dumps(job, ensure_ascii=False, indent=2) + "\n"
                )
                if job["status"] != previous:
                    print(json.dumps({"model": model, "status": job["status"]}), flush=True)
                    previous = job["status"]
                if job["status"] == "completed":
                    break
                if job["status"] in {"failed", "deleted", "delete_failed"}:
                    raise RuntimeError(job.get("error") or job["status"])
                time.sleep(2)
            else:
                raise TimeoutError(f"验收等待超时，任务仍可按 ID 核对：{payload['id']}")
            assert job["lip_sync_model"] == model and len(job["outputs"]) == 1
            file = job["outputs"][0]
            response = client.get(f"/api/files/{file['id']}?download=true")
            response.raise_for_status()
            video = output / f"{model}.mp4"
            video.write_bytes(response.content)
            media = json.loads(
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
            v = next(s for s in media["streams"] if s["codec_type"] == "video")
            a = next(s for s in media["streams"] if s["codec_type"] == "audio")
            assert (v["width"], v["height"]) == (job["output_width"], job["output_height"])
            assert abs(float(v["duration"]) - sound["duration"]) < 0.05
            assert abs(float(a["duration"]) - sound["duration"]) < 0.05
            original, decoded = pcm(audio), pcm(video)
            length = min(len(original), len(decoded))
            correlation = float(np.corrcoef(original[:length], decoded[:length])[0, 1])
            assert correlation > 0.99
            report = {
                "model": model,
                "job_id": job["id"],
                "file_id": file["id"],
                "elapsed_seconds": time.monotonic() - started,
                "source_audio_correlation": correlation,
                "media": media,
            }
            reports.append(report)
            (output / "report.json").write_text(
                json.dumps(reports, ensure_ascii=False, indent=2) + "\n"
            )
            print(json.dumps({k: v for k, v in report.items() if k != "media"}), flush=True)
        response = client.post("/api/lip-sync/release", headers=headers)
        response.raise_for_status()
        print("Both models generated and downloaded; idle models released", flush=True)


if __name__ == "__main__":
    main()
