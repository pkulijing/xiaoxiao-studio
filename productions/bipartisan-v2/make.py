"""复用原制作客户端，逐镜头保存用户委托作品的配音和动态素材。"""

import argparse
import fcntl
import hashlib
import importlib.util
import io
import json
import mimetypes
import subprocess
import urllib.request
import uuid
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "original_production", ROOT / "productions/bipartisan/produce.py"
)
original = importlib.util.module_from_spec(spec)
spec.loader.exec_module(original)


def run(args):
    return subprocess.run(args, check=True, capture_output=True, timeout=600)


def duration(path):
    return float(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(path),
            ]
        ).stdout
    )


class Production(original.Production):
    def upload_file(self, key, path):
        relative = str(path.relative_to(self.directory))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if key in self.state:
            entry = self.state[key]
            if entry["local"] != relative:
                raise ValueError(f"{key}: 参考素材已变更，请先归档旧记录")
            saved_digest = entry.get("sha256")
            if saved_digest is None:
                with self.http.open(
                    self.api + "/api/files/" + entry["file"]["id"], timeout=180
                ) as response:
                    cached_content = response.read()
                saved_digest = hashlib.sha256(cached_content).hexdigest()
                if mime.startswith("image/"):
                    # The website strips metadata and downsizes uploaded images to 1024.
                    with (
                        Image.open(path) as source,
                        Image.open(io.BytesIO(cached_content)) as cached,
                    ):
                        expected = ImageOps.exif_transpose(source).convert("RGB")
                        expected.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                        uploaded = cached.convert("RGB")
                        if (
                            expected.size == uploaded.size
                            and ImageChops.difference(expected, uploaded).getbbox() is None
                        ):
                            saved_digest = digest
            if saved_digest != digest:
                raise ValueError(f"{key}: 参考素材已变更，请先归档旧记录")
            if entry.get("sha256") is None:
                entry["sha256"] = digest
                self.save()
            return entry["file"]["id"]
        boundary = "minimax-" + uuid.uuid4().hex
        data = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
            + path.read_bytes()
            + f"\r\n--{boundary}--\r\n".encode()
        )
        req = urllib.request.Request(
            self.api + "/api/files",
            data,
            {
                "Content-Type": "multipart/form-data; boundary=" + boundary,
                "X-CSRF-Token": self.csrf,
                "X-MiniMax-Origin": self.spec["origin"],
            },
        )
        with self.http.open(req, timeout=180) as r:
            file = json.load(r)
        self.state[key] = {"file": file, "local": relative, "sha256": digest}
        self.save()
        return file["id"]

    def make(self, stage, only=None):
        shots = [s for s in self.spec["shots"] if not only or s["id"] == only]
        if stage == "audio":
            for shot in shots:
                role = self.spec["characters"][shot["character"]]
                reference = self.upload_file(
                    "voice_reference_" + shot["character"], self.directory / role["reference"]
                )
                self.job(
                    "audio_" + shot["id"],
                    {
                        "workflow": "tts",
                        "audio_model": self.spec["audio_model"],
                        "language": "English",
                        "prompt": shot["dialogue"],
                        "instruct": shot.get("delivery", role.get("delivery", "")),
                        "reference_id": reference,
                        "reference_text": role["reference_text"],
                        "seed": role["seed"],
                    },
                )
        elif stage == "timing":
            for shot in shots:
                key = "padded_" + shot["id"]
                source_entry = self.state["audio_" + shot["id"]]
                source = self.directory / source_entry["local"]
                timing_input = {
                    "source_id": source_entry.get("id"),
                    "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                    "leading": shot["leading"],
                    "slot_seconds": shot["end"] - shot["start"],
                    "reserve": 0.65 if shot["id"] == "T4" else 0.16,
                }
                if key in self.state:
                    if self.state[key].get("timing_input") != timing_input:
                        raise ValueError(f"{key}: 参数已变更或缓存缺少输入记录，请先归档旧版本")
                    continue
                clean = self.directory / "assets" / ("clean_" + shot["id"] + ".wav")
                source = self.directory / self.state["audio_" + shot["id"]]["local"]
                silence = "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB:start_silence=0.03"
                run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-y",
                        "-i",
                        str(source),
                        "-af",
                        silence + ",areverse," + silence + ",areverse",
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        str(clean),
                    ]
                )
                speech = duration(clean)
                slot = shot["end"] - shot["start"]
                reserve = 0.65 if shot["id"] == "T4" else 0.16
                available = slot - shot["leading"] - reserve
                speed = max(1.0, speech / available)
                if speed > 1.13:
                    raise ValueError(
                        f"{shot['id']}: speech {speech:.3f}s does not fit {available:.3f}s; regenerate delivery, never truncate words"
                    )
                dest = self.directory / "assets" / (key + ".wav")
                run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-y",
                        "-i",
                        str(clean),
                        "-af",
                        f"atempo={speed:.8f},adelay={round(shot['leading'] * 1000)},asetpts=N/SR/TB,apad,atrim=duration={slot}",
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        str(dest),
                    ]
                )
                self.upload_file(key, dest)
                self.state[key]["timing_input"] = timing_input
                self.state[key]["parameters"] = {
                    "speech_seconds": speech,
                    "speed": speed,
                    "leading": shot["leading"],
                    "slot_seconds": slot,
                    "speech_end": shot["leading"] + speech / speed,
                }
                self.save()
                print(shot["id"], self.state[key]["parameters"], flush=True)
        elif stage == "video":
            for shot in shots:
                if shot["character"] == "narrator":
                    continue
                image = self.upload_file(
                    "image_" + shot["character"],
                    self.directory / "assets" / ("image_" + shot["character"] + ".png"),
                )
                audio = self.state["padded_" + shot["id"]]["file"]["id"]
                if shot.get("video_audio"):
                    audio = self.upload_file(
                        "driver_" + shot["id"], self.directory / shot["video_audio"]
                    )
                prompt = "A person speaks naturally with precise lip movements synchronized to the supplied audio. Locked static camera, subtle natural head movement and blinking. Preserve facial identity, age, hairstyle, clothing, lighting and room. No text, no logos, no extra people."
                prompt = shot.get("video_prompt", prompt)
                if shot["id"] == "PM":
                    prompt += " During the first two seconds, slowly set the coffee cup on the table, then look into camera and speak with dry bafflement. Remain still afterwards."
                if shot["id"].startswith("NEWS_"):
                    prompt += " Solemn authoritative news presentation, emphasizing a historic victory. One continuous medium closeup, no camera cuts. Keep the shoulder display blank."
                self.job(
                    "video_" + shot["id"],
                    {
                        "workflow": "lip_sync",
                        "lip_sync_model": self.spec["lip_sync_model"],
                        "target_id": image,
                        "reference_id": audio,
                        "prompt": prompt,
                        "seed": shot.get(
                            "video_seed", self.spec["characters"][shot["character"]]["seed"]
                        ),
                    },
                )
                if shot.get("video_trim_start"):
                    key = "video_" + shot["id"]
                    raw = self.directory / self.state[key]["local"]
                    trimmed = self.directory / "assets" / ("edited_" + key + ".mp4")
                    run(
                        [
                            "ffmpeg",
                            "-v",
                            "error",
                            "-y",
                            "-ss",
                            str(shot["video_trim_start"]),
                            "-i",
                            str(raw),
                            "-i",
                            str(self.directory / self.state["padded_" + shot["id"]]["local"]),
                            "-map",
                            "0:v:0",
                            "-map",
                            "1:a:0",
                            "-t",
                            str(shot["end"] - shot["start"]),
                            "-c:v",
                            "libx264",
                            "-crf",
                            "18",
                            "-pix_fmt",
                            "yuv420p",
                            "-c:a",
                            "aac",
                            str(trimmed),
                        ]
                    )
                    self.state[key].update(
                        raw_local=str(raw.relative_to(self.directory)),
                        local=str(trimmed.relative_to(self.directory)),
                        postprocess={
                            "trim_start": shot["video_trim_start"],
                            "seconds": shot["end"] - shot["start"],
                        },
                    )
                    self.save()
        elif stage == "broll":
            for key in ["protest", "grid"]:
                image = self.upload_file(
                    "plate_" + key, self.directory / "assets" / ("plate_" + key + ".png")
                )
                self.job(
                    "broll_" + key,
                    {
                        "workflow": "i2v",
                        "target_id": image,
                        "seconds": 2,
                        "seed": 6330,
                        "prompt": "Static camera, subtle natural motion, realistic cinematic political thriller atmosphere. Preserve composition, objects, and all existing lettering exactly: NO NEW DATA CENTERS. No added writing, no extra people, no distortions."
                        if key == "protest"
                        else "Static camera, subtle natural motion, realistic cinematic political thriller atmosphere. Preserve composition and objects. No writing, no extra people, no distortions.",
                    },
                )
        elif stage == "music":
            raise ValueError(
                "User requires existing authentic recordings; music generation is disabled"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["audio", "timing", "video", "broll", "music"])
    parser.add_argument("--only")
    args = parser.parse_args()
    directory = Path(__file__).resolve().parent
    with (directory / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Production(directory).make(args.stage, args.only)
