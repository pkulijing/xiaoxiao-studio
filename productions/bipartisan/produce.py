"""通过现有网站 API 制作《两党共识》核心样片；不安装或修改模型。"""

import argparse
import http.cookiejar
import json
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

from dotenv import dotenv_values


class Production:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.spec = json.loads((self.directory / "project.json").read_text())
        self.state_path = self.directory / "run.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.api = self.spec["api"]
        self.http = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )
        password = dotenv_values(self.spec["configuration_file"])["MOBILE_PASSWORD"]
        self.csrf = None
        self.csrf = self.request("/api/login", {"password": password})["csrf_token"]

    def request(self, path, body=None):
        headers = {"X-MiniMax-Origin": "user"}
        data = None
        if body is not None:
            headers.update({"Content-Type": "application/json"})
            if self.csrf:
                headers["X-CSRF-Token"] = self.csrf
            data = json.dumps(body).encode()
        with self.http.open(
            urllib.request.Request(self.api + path, data, headers), timeout=120
        ) as r:
            return json.load(r)

    def save(self):
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(self.state_path)

    def job(self, key, payload):
        entry = self.state.setdefault(key, {})
        if "id" not in entry:
            entry.update(id=str(uuid.uuid4()), request=payload, status="not_submitted")
            self.save()
        if entry["request"] != payload:
            raise ValueError(f"{key}: 参数已变更，请先归档旧版本记录，避免复用过期素材")
        if entry["status"] == "not_submitted":
            result = self.request("/api/jobs", {"id": entry["id"], **entry["request"]})
            entry["status"] = result["status"]
            self.save()
            print(f"{key}: submitted {entry['id']}", flush=True)
        deadline = time.monotonic() + 1800
        last_status = None
        while time.monotonic() < deadline:
            result = self.request("/api/jobs/" + entry["id"])
            if result["status"] != last_status:
                print(f"{key}: {result['status']}", flush=True)
                last_status = result["status"]
            entry.update(status=result["status"], result=result)
            self.save()
            if result["status"] == "completed":
                if not result["outputs"]:
                    raise RuntimeError(f"{key}: completed without output")
                output = result["outputs"][0]
                local = self.directory / "assets" / (key + Path(output["name"]).suffix)
                local.parent.mkdir(exist_ok=True)
                if not local.exists():
                    with self.http.open(self.api + "/api/files/" + output["id"], timeout=120) as r:
                        local.write_bytes(r.read())
                entry["local"] = str(local.relative_to(self.directory))
                self.save()
                return output["id"]
            if result["status"] in {"failed", "cancelled", "interrupted", "unknown"}:
                raise RuntimeError(f"{key}: {result.get('error') or result['status']}")
            time.sleep(3)
        raise TimeoutError(f"{key}: timeout; original job retained for resume")

    def upload_file(self, key, path):
        if key in self.state:
            return self.state[key]["file"]["id"]
        boundary = "minimax-" + uuid.uuid4().hex
        data = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                "Content-Type: audio/wav\r\n\r\n"
            ).encode()
            + path.read_bytes()
            + f"\r\n--{boundary}--\r\n".encode()
        )
        req = urllib.request.Request(
            self.api + "/api/files",
            data,
            {
                "Content-Type": "multipart/form-data; boundary=" + boundary,
                "X-CSRF-Token": self.csrf,
                "X-MiniMax-Origin": "user",
            },
        )
        with self.http.open(req, timeout=120) as response:
            file = json.load(response)
        self.state[key] = {"file": file, "local": str(path.relative_to(self.directory))}
        self.save()
        return file["id"]

    def convert_voices(self):
        for role, source in self.spec["voice_sources"].items():
            if "reference" not in source:
                continue
            self.upload_file("real_reference_" + role, self.directory / source["reference"])
        for shot in self.spec["shots"]:
            role = shot["character"]
            if role not in {"president", "pelosi"}:
                continue
            source = self.state["audio_" + shot["id"]]["result"]["outputs"][0]["id"]
            reference = self.state["real_reference_" + role]["file"]["id"]
            self.job(
                "voice_" + shot["id"],
                {
                    "workflow": "voice_convert",
                    "audio_model": "meanvc2",
                    "target_id": source,
                    "reference_id": reference,
                    "conversion_mode": "preserve",
                    "seed": 5600,
                },
            )

    def prepare_timing(self):
        for shot in self.spec["shots"]:
            key = "padded_" + shot["id"]
            kind = "voice_" if shot["character"] in {"president", "pelosi"} else "audio_"
            source_entry = self.state[kind + shot["id"]]
            parameters = {
                "source_id": source_entry["result"]["outputs"][0]["id"],
                "hold_after": shot["hold_after"],
                "speed": 0.9,
                "leading_silence": 0.18,
            }
            if key in self.state:
                if self.state[key].get("parameters") != parameters:
                    raise ValueError(f"{key}: 音轨或停顿参数已变更，请先归档旧版本记录")
                continue
            source = self.directory / source_entry["local"]
            destination = self.directory / "assets" / (key + ".wav")
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-y",
                    "-i",
                    str(source),
                    "-af",
                    f"atempo=0.9,adelay=180,apad=pad_dur={shot['hold_after']}",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    str(destination),
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
            self.upload_file(key, destination)
            self.state[key]["parameters"] = parameters
            self.save()

    def run(self, stage):
        if stage in {"images", "all"}:
            for name, character in self.spec["characters"].items():
                self.job(
                    "image_" + name,
                    {
                        "workflow": "z_image",
                        "aspect": "landscape",
                        "prompt": character["image_prompt"],
                        "seed": character["seed"],
                    },
                )
        if stage in {"audio", "all"}:
            references = {}
            for shot in self.spec["shots"]:
                role = shot["character"]
                body = {
                    "workflow": "tts",
                    "audio_model": "ming3",
                    "language": "English",
                    "prompt": shot["dialogue"],
                    "seed": self.spec["characters"][role]["seed"],
                    "instruct": self.spec["characters"][role]["voice_prompt"],
                }
                if role in references:
                    body.update(
                        reference_id=references[role][0], reference_text=references[role][1]
                    )
                audio = self.job("audio_" + shot["id"], body)
                references.setdefault(role, (audio, shot["dialogue"]))
        if stage in {"voices", "all"}:
            self.convert_voices()
        if stage in {"timing", "all"}:
            self.prepare_timing()
        if stage in {"video", "all"}:
            for shot in self.spec["shots"]:
                image = self.state["image_" + shot["character"]]["result"]["outputs"][0]["id"]
                audio = self.state["padded_" + shot["id"]]["file"]["id"]
                self.job(
                    "video_" + shot["id"],
                    {
                        "workflow": "lip_sync",
                        "lip_sync_model": "soulx",
                        "target_id": image,
                        "reference_id": audio,
                    },
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["images", "audio", "voices", "timing", "video", "all"])
    args = parser.parse_args()
    Production(Path(__file__).resolve().parent).run(args.stage)
