"""按固定契约串行执行 ComfyUI 指令遵循对照，保存请求、历史与所有图片。"""

import argparse
import json
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "configs/moss_benchmark"
PROMPT = (CONFIG / "prompt.txt").read_text(encoding="utf-8").rstrip("\n")
SEEDS = (42, 123, 2026)
NEGATIVE = "nsfw, worst quality, bad anatomy, watermark, jpeg artifact"


def build_layout():
    return json.loads((CONFIG / "layout.json").read_text(encoding="utf-8"))


def build_graph(group, seed, prefix, *, text_device="default", tiled=False):
    if group not in "ABC" or len(group) != 1:
        raise ValueError(f"未知组别：{group}")
    if seed not in SEEDS:
        raise ValueError(f"正式对照仅允许 seed {SEEDS}")
    moss = group != "C"
    graph = {
        "1": {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": "moss_image_sft_int8_convrot.safetensors"
                if moss
                else "z_image_turbo_int8_convrot.safetensors",
                "weight_dtype": "default",
            },
        },
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "qwen3.5_9b_int8_convrot.safetensors"
                if moss
                else "qwen_3_4b_fp8_mixed.safetensors",
                "type": "moss_image" if moss else "lumina2",
                "device": text_device,
            },
        },
        "3": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": "flux2-vae_small.safetensors" if moss else "ae.safetensors"},
        },
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["2", 0],
                "text": json.dumps(build_layout(), ensure_ascii=False) if group == "B" else PROMPT,
            },
        },
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": NEGATIVE}},
        "6": {
            "class_type": "EmptyFlux2LatentImage" if moss else "EmptySD3LatentImage",
            "inputs": {"width": 1024, "height": 1024, "batch_size": 1},
        },
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0] if moss else ["11", 0],
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["6", 0],
                "seed": seed,
                "steps": 25 if moss else 8,
                "cfg": 2.5 if moss else 1,
                "sampler_name": "er_sde" if moss else "res_multistep",
                "scheduler": "simple",
                "denoise": 1,
            },
        },
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }
    if not moss:
        graph["5"] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}}
        graph["11"] = {
            "class_type": "ModelSamplingAuraFlow",
            "inputs": {"model": ["1", 0], "shift": 3},
        }
    if tiled:
        graph["8"]["class_type"] = "VAEDecodeTiled"
        graph["8"]["inputs"].update(tile_size=512, overlap=64, temporal_size=64, temporal_overlap=8)
    return graph


class ComfyHttp:
    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")

    def json(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    def binary(self, path):
        with urllib.request.urlopen(self.base_url + path, timeout=60) as response:
            return response.read()


class LocalWaitCancelled(RuntimeError):
    """仅停止本地等待，服务端 GPU 任务可能仍在运行。"""


class BenchmarkRunner:
    def __init__(
        self,
        client,
        output,
        *,
        clock=time.monotonic,
        sleep=time.sleep,
        timeout=7200,
        poll_seconds=1,
    ):
        self.client = client
        self.output = Path(output)
        self.clock = clock
        self.sleep = sleep
        self.timeout = timeout
        self.poll_seconds = poll_seconds

    @staticmethod
    def save(path, value):
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def run(self, group, seed, run_id, *, text_device="default", tiled=False, cancel_event=None):
        def check_cancelled():
            if cancel_event is not None and cancel_event.is_set():
                raise LocalWaitCancelled(
                    "已停止本地等待；未取消服务端 GPU 任务。进行中的 HTTP 读操作最多等待 60 秒 socket 超时，非整次请求硬时限。"
                )

        directory = self.output / run_id
        directory.mkdir(parents=True, exist_ok=False)
        graph = build_graph(
            group, seed, f"moss_benchmark/{run_id}", text_device=text_device, tiled=tiled
        )
        request = {
            "prompt": graph,
            "client_id": getattr(self.client, "client_id", str(uuid.uuid4())),
        }
        self.save(directory / "request.json", request)
        if group == "B":
            self.save(directory / "layout.json", build_layout())
        start = self.clock()
        result = {
            "group": group,
            "seed": seed,
            "run_id": run_id,
            "submitted_at_utc": datetime.now(UTC).isoformat(),
            "status": "failed",
            "sampling_seconds": None,
            "node_seconds": None,
            "timing_note": "HTTP history 无逐节点起止事件；采样与加载耗时需结合服务日志。总耗时含排队、轮询及图片取回。",
            "slg": False,
            "text_device": text_device,
            "vae_tiled": tiled,
            "images": [],
        }
        try:
            check_cancelled()
            submitted = self.client.json("POST", "/prompt", request)
            self.save(directory / "submission.json", submitted)
            if (
                submitted.get("error")
                or submitted.get("node_errors")
                or not submitted.get("prompt_id")
            ):
                raise RuntimeError(f"ComfyUI 拒绝请求：{submitted}")
            prompt_id = submitted["prompt_id"]
            result["prompt_id"] = prompt_id
            with (directory / "polls.jsonl").open("x", encoding="utf-8") as polls:
                while True:
                    check_cancelled()
                    response = self.client.json(
                        "GET", f"/history/{urllib.parse.quote(prompt_id, safe='')}"
                    )
                    polls.write(
                        json.dumps(
                            {"elapsed_seconds": self.clock() - start, "response": response},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    polls.flush()
                    check_cancelled()
                    if prompt_id in response:
                        history = response[prompt_id]
                        self.save(directory / "history.json", history)
                        status = history.get("status", {})
                        messages = status.get("messages", [])
                        if status.get("status_str") == "error" or any(
                            event[0] in ("execution_error", "execution_interrupted")
                            for event in messages
                        ):
                            raise RuntimeError("ComfyUI 执行失败，详见 history.json")
                        if status.get("completed") and status.get("status_str") == "success":
                            break
                    if self.clock() - start >= self.timeout:
                        raise TimeoutError("等待超时；服务可能仍在执行，未自动重提或取消任务")
                    if cancel_event is None:
                        self.sleep(self.poll_seconds)
                    else:
                        cancel_event.wait(self.poll_seconds)
            images = [
                image
                for output in history.get("outputs", {}).values()
                for image in output.get("images", [])
            ]
            if not images:
                raise RuntimeError("执行结束但未返回任何图片")
            image_dir = directory / "images"
            image_dir.mkdir()
            for index, image in enumerate(images):
                check_cancelled()
                target = image_dir / f"{index:03d}-{Path(image['filename']).name}"
                data = self.client.binary("/view?" + urllib.parse.urlencode(image))
                check_cancelled()
                with target.open("xb") as stream:
                    stream.write(data)
                result["images"].append(str(target.relative_to(directory)))
            check_cancelled()
            result["status"] = "success"
        except Exception as error:
            if isinstance(error, LocalWaitCancelled):
                result["status"] = "cancelled"
            result["error"] = str(error)
            if isinstance(error, urllib.error.HTTPError):
                self.save(
                    directory / "http_error.json",
                    {
                        "status": error.code,
                        "reason": error.reason,
                        "body": error.read().decode("utf-8", errors="replace"),
                    },
                )
            (directory / "failure.log").write_text(traceback.format_exc(), encoding="utf-8")
        finally:
            result["total_seconds"] = self.clock() - start
            self.save(directory / "result.json", result)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8188")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--groups", nargs="+", choices=list("ABC"), default=list("AB"))
    parser.add_argument("--seeds", type=int, nargs="+", choices=SEEDS, default=SEEDS)
    parser.add_argument("--text-device", choices=["default", "cpu"], default="default")
    parser.add_argument("--tiled", action="store_true")
    parser.add_argument("--timeout", type=float, default=7200)
    parser.add_argument("--export-only", action="store_true", help="只导出 API 图，不请求服务")
    args = parser.parse_args()
    runner = BenchmarkRunner(ComfyHttp(args.url), args.output, timeout=args.timeout)
    for group in args.groups:
        for seed in args.seeds:
            run_id = f"{group}-seed{seed}-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
            if args.export_only:
                args.output.mkdir(parents=True, exist_ok=True)
                runner.save(
                    args.output / f"{run_id}.json",
                    build_graph(
                        group,
                        seed,
                        f"moss_benchmark/{run_id}",
                        text_device=args.text_device,
                        tiled=args.tiled,
                    ),
                )
                continue
            result = runner.run(group, seed, run_id, text_device=args.text_device, tiled=args.tiled)
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if result["status"] != "success":
                raise SystemExit(1)


if __name__ == "__main__":
    main()
