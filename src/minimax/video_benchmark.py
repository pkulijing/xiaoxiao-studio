"""通过网站真实API跑可续跑的视频对照；所有新任务与上传素材标记development。"""

import argparse
import json
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import dotenv_values

from minimax.repo_paths import main_checkout
from minimax.video_models import execution_metrics

CASES = {
    "near": {
        "image": "Cinematic photorealistic close-up of a fictional middle-aged woman with short dark curly hair, brown eyes, wearing a navy jacket, in a softly lit meeting room. Clearly visible natural face and hands. No text. Horizontal composition.",
        "motion": 'One continuous close-up shot. The woman slowly turns her head slightly, blinks naturally, then clearly says: "Perhaps we can agree." Natural synchronized speech, quiet room tone. Preserve her face and clothing. No cuts, no music.',
    },
    "far": {
        "image": "Cinematic photorealistic wide shot of a fictional woman with short dark curly hair in a navy jacket and a fictional grey-haired man in a beige suit, seated opposite each other across a meeting table. Both faces visible but small in the frame. Papers and a glass on the table, consistent soft indoor lighting. No text. Horizontal composition.",
        "motion": "One continuous wide shot. Camera slowly pushes toward the two people. The woman nods and the man turns toward her, briefly raising his hand in front of his face. Preserve both identities, clothing, seating and table geometry. Quiet room tone, no dialogue or music, no cuts.",
    },
    "sync": {
        "image": "Cinematic photorealistic medium shot of a fictional adult man with short brown hair, wearing a plain grey shirt, hands held apart in front of his chest, in a quiet meeting room. Face and both hands clearly visible. No text. Horizontal composition.",
        "motion": "One continuous fixed medium shot. The man claps his hands exactly once near the middle of the shot, then separates his hands and remains still. One sharp clap sound exactly when his palms meet, otherwise quiet room tone. Natural face and hands, no speech, no music, no cuts.",
    },
}


class VideoBenchmark:
    def __init__(self, client, directory, *, sleep=time.sleep, clock=time.monotonic, sample=None):
        self.client = client
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "run.json"
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.sleep, self.clock = sleep, clock
        self.sample = sample or (lambda: {})

    def save(self):
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(self.path)

    def job(self, key, payload):
        entry = self.state.get(key)
        first = entry is None
        if first:
            entry = {"id": str(uuid4()), "request": payload, "observations": []}
            self.state[key] = entry
            # 意图先落盘；响应丢失时只GET原ID，不重新POST制造重复任务。
            self.save()
        if entry["request"] != payload:
            raise ValueError(f"{key}: 参数已改变，请使用新的结果目录")
        started = self.clock()
        if first:
            response = self.client.post("/api/jobs", json={"id": entry["id"], **payload})
        else:
            response = self.client.get("/api/jobs/" + entry["id"])
        deadline = started + 3600
        while True:
            response.raise_for_status()
            job = response.json()
            if job.get("id") != entry["id"]:
                raise ValueError("网站未确认原任务ID，停止后续生成")
            if job.get("origin") != "development":
                raise ValueError("验证任务未标记development，停止后续生成")
            if payload.get("workflow") == "i2v" and job.get("video_model", "h3") != payload.get(
                "video_model", "h3"
            ):
                raise ValueError("网站未采用请求的视频模型，停止后续生成")
            entry["result"] = job
            entry["observations"].append(
                {
                    "poll_seconds": round(self.clock() - started, 3),
                    "status": job["status"],
                    "progress": job.get("progress"),
                    "resources": self.sample(),
                }
            )
            self.save()
            if job["status"] == "completed":
                if not job.get("outputs"):
                    raise ValueError("后端报告完成但没有输出")
                return job
            if job["status"] not in {"submitting", "queued", "running"}:
                raise RuntimeError(f"{key}: {job['status']}: {job.get('error')}")
            if self.clock() >= deadline:
                raise TimeoutError(f"{key}: 等待超时，保留原ID，重新运行可继续核对")
            self.sleep(3)
            response = self.client.get("/api/jobs/" + entry["id"])

    def video(self, key, target, prompt, model, seed, steps=None):
        payload = {
            "workflow": "i2v",
            "target_id": target,
            "prompt": prompt,
            "seed": seed,
            "seconds": 5,
            "video_model": model,
        }
        if steps is not None:
            payload["video_steps"] = steps
        result = self.job(key, payload)
        output = result["outputs"][0]
        local = self.directory / f"{key}.mp4"
        if not local.exists():
            with self.client.stream("GET", "/api/files/" + output["id"]) as response:
                response.raise_for_status()
                part = local.with_suffix(".mp4.part")
                with part.open("wb") as stream:
                    for chunk in response.iter_bytes():
                        stream.write(chunk)
                part.replace(local)
        self.state[key]["local"] = str(local)
        self.save()
        return local

    def run(self, stage, finalist):
        # 每组复用同一张已生成图片，图片生成也走网站development来源。
        targets = {}
        for name, case in CASES.items():
            result = self.job(
                "reference_" + name,
                {"workflow": "moss", "prompt": case["image"], "aspect": "landscape", "seed": 42},
            )
            targets[name] = result["outputs"][0]["id"]
        models = (
            ("h3", "flash_int8", "flash_q8", "flash_q4") if stage == "screen" else ("h3", finalist)
        )
        if stage in {"screen", "repeat"}:
            seed = 42 if stage == "screen" else 43
            for model in models:
                for name, case in CASES.items():
                    self.video(
                        f"{stage}_{model}_{name}_{seed}",
                        targets[name],
                        case["motion"],
                        model,
                        seed,
                        None if model == "h3" else 6,
                    )
        elif stage == "steps":
            for steps in (4, 8):
                for seed in (42, 43):
                    self.video(
                        f"steps_{finalist}_{steps}_{seed}",
                        targets["far"],
                        CASES["far"]["motion"],
                        finalist,
                        seed,
                        steps,
                    )
        else:
            for model in models:
                first = self.video(
                    f"continuity_{model}_1",
                    targets["near"],
                    CASES["near"]["motion"],
                    model,
                    44,
                    None if model == "h3" else 6,
                )
                key = f"tail_{model}"
                if key not in self.state:
                    tail = self.directory / f"{key}.png"
                    subprocess.run(
                        [
                            "ffmpeg",
                            "-v",
                            "error",
                            "-y",
                            "-i",
                            str(first),
                            "-vf",
                            "select=eq(n\\,119)",
                            "-frames:v",
                            "1",
                            str(tail),
                        ],
                        check=True,
                        timeout=60,
                    )
                    with tail.open("rb") as stream:
                        response = self.client.post(
                            "/api/files", files={"file": (tail.name, stream, "image/png")}
                        )
                    response.raise_for_status()
                    self.state[key] = response.json()
                    if self.state[key].get("origin") != "development":
                        raise ValueError("尾帧上传未标记development")
                    self.save()
                self.video(
                    f"continuity_{model}_2",
                    self.state[key]["id"],
                    CASES["near"]["motion"],
                    model,
                    45,
                    None if model == "h3" else 6,
                )


def sample_resources():
    """整卡及系统内存采样，不能冒充进程分配峰值。"""
    result = {"scope": "whole_gpu_and_system", "timestamp": time.time()}
    try:
        process = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        used, utilization = process.stdout.strip().splitlines()[0].split(",")
        result.update(gpu_used_mib=int(used), gpu_utilization=int(utilization))
        memory = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            name, raw = line.split(":", 1)
            memory[name] = int(raw.strip().split()[0]) * 1024
        result.update(
            system_available_bytes=memory["MemAvailable"],
            system_swap_used_bytes=memory["SwapTotal"] - memory["SwapFree"],
        )
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        result["error"] = "资源采样不可用；本条不计为零占用"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stage", choices=("screen", "repeat", "continuity", "steps"), default="screen"
    )
    parser.add_argument(
        "--finalist", choices=("flash_int8", "flash_q8", "flash_q4"), default="flash_int8"
    )
    parser.add_argument("--url", default="http://127.0.0.1:8189")
    parser.add_argument("--directory", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    main_root = main_checkout(root)
    values = {**dotenv_values(main_root / ".env.local"), **dotenv_values(root / ".env.local")}
    directory = args.directory or main_root / ".mobile-data/benchmarks/hyperflow"
    with httpx.Client(
        base_url=args.url, timeout=120, trust_env=False, headers={"X-MiniMax-Origin": "development"}
    ) as client:
        response = client.post("/api/login", json={"password": values["MOBILE_PASSWORD"]})
        response.raise_for_status()
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        capabilities = client.get("/api/video/capabilities")
        capabilities.raise_for_status()
        rows = capabilities.json()["models"]
        required = (
            {"h3", "flash_int8", "flash_q8", "flash_q4"}
            if args.stage == "screen"
            else {"h3", args.finalist}
        )
        if not required <= {row["id"] for row in rows if row["available"]}:
            raise ValueError("所需模型尚未全部就绪；不启动生成")
        bench = VideoBenchmark(client, directory, sample=sample_resources)
        bench.run(args.stage, args.finalist)
        # 原始Comfy历史保存真实graph、缓存和执行时间；轮询进度仅是近似观察，不当作节点精确计时。
        with httpx.Client(
            base_url=values.get("COMFY_URL", "http://127.0.0.1:8188"), timeout=30, trust_env=False
        ) as backend:
            for entry in bench.state.values():
                if not isinstance(entry, dict) or "request" not in entry:
                    continue
                response = backend.get("/history/" + entry["id"])
                response.raise_for_status()
                record = response.json().get(entry["id"])
                if record is not None:
                    entry["backend_history"] = record
                    entry["metrics"] = execution_metrics(record)
        bench.save()
    print(f"{args.stage}: 完成，结果与任务ID见 {bench.path}")


if __name__ == "__main__":
    main()
