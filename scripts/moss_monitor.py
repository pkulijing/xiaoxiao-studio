"""定期记录全卡显存、系统内存及 ComfyUI 进程 RSS；异常保留为空值和错误。"""

import argparse
import csv
import io
import json
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

GPU_FIELDS = "timestamp,index,memory.used,memory.total,utilization.gpu"
MEM_FIELDS = ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")
PROCESS_FIELDS = ("VmRSS", "VmHWM")


def utc_now():
    return datetime.now(UTC).isoformat()


def read_text(path):
    return path.read_text(encoding="utf-8")


def parse_gpu(text):
    result = []
    for row in csv.reader(io.StringIO(text), skipinitialspace=True):
        if not row:
            continue
        if len(row) != 5:
            raise ValueError(f"nvidia-smi CSV 列数异常：{row}")
        timestamp, index, used, total, utilization = (value.strip() for value in row)
        result.append(
            {
                "timestamp": timestamp,
                "index": int(index),
                "memory_used_MiB": int(used) if used.isdigit() else None,
                "memory_total_MiB": int(total) if total.isdigit() else None,
                "utilization_percent": int(utilization) if utilization.isdigit() else None,
            }
        )
    if not result:
        raise ValueError("nvidia-smi 未返回任何 GPU")
    return result


def parse_proc(text, keys):
    result = {f"{key}_KiB": None for key in keys}
    for line in text.splitlines():
        name, separator, value = line.partition(":")
        if separator and name in keys:
            parts = value.split()
            if len(parts) != 2 or parts[1] != "kB":
                raise ValueError(f"/proc 字段单位异常：{line}")
            result[f"{name}_KiB"] = int(parts[0])
    return result


def collect(pid, *, run=subprocess.run, read=read_text, clock=time.monotonic, wall=utc_now):
    start = clock()
    sample = {
        "walltime_utc": wall(),
        "monotonic_seconds": start,
        "pid": pid,
        "gpus": None,
        "system": None,
        "process": None,
        "errors": [],
    }
    try:
        completed = run(
            ["nvidia-smi", f"--query-gpu={GPU_FIELDS}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
            timeout=3,
        )
        sample["gpus"] = parse_gpu(completed.stdout)
        for gpu in sample["gpus"]:
            missing = [key for key, value in gpu.items() if value is None]
            if missing:
                sample["errors"].append(
                    {"source": "nvidia-smi", "error": f"GPU {gpu['index']} 字段不可用：{missing}"}
                )
    except Exception as error:
        sample["errors"].append({"source": "nvidia-smi", "error": str(error)})
    for name, path, fields in (
        ("system", Path("/proc/meminfo"), MEM_FIELDS),
        ("process", Path(f"/proc/{pid}/status"), PROCESS_FIELDS),
    ):
        try:
            sample[name] = parse_proc(read(path), fields)
            missing = [key for key, value in sample[name].items() if value is None]
            if missing:
                sample["errors"].append({"source": str(path), "error": f"字段不可用：{missing}"})
        except Exception as error:
            sample["errors"].append({"source": str(path), "error": str(error)})
    sample["collection_seconds"] = clock() - start
    return sample


def summarize(samples):
    gpu = {}
    rss = []
    hwm = []
    system_used = []
    swap_used = []
    count = 0
    errors = 0
    first = None
    last = None
    for sample in samples:
        count += 1
        errors += bool(sample["errors"])
        timestamp = sample["monotonic_seconds"]
        if first is None:
            first = timestamp
        last = timestamp
        for item in sample["gpus"] or []:
            used = item["memory_used_MiB"]
            if used is None:
                continue
            index = str(item["index"])
            if index not in gpu:
                gpu[index] = {"baseline_memory_used_MiB": used, "peak_memory_used_MiB": used}
            gpu[index]["peak_memory_used_MiB"] = max(gpu[index]["peak_memory_used_MiB"], used)
        process = sample["process"] or {}
        if process.get("VmRSS_KiB") is not None:
            rss.append(process["VmRSS_KiB"])
        if process.get("VmHWM_KiB") is not None:
            hwm.append(process["VmHWM_KiB"])
        system = sample["system"] or {}
        if system.get("MemTotal_KiB") is not None and system.get("MemAvailable_KiB") is not None:
            system_used.append(system["MemTotal_KiB"] - system["MemAvailable_KiB"])
        if system.get("SwapTotal_KiB") is not None and system.get("SwapFree_KiB") is not None:
            swap_used.append(system["SwapTotal_KiB"] - system["SwapFree_KiB"])
    return {
        "sample_count": count,
        "samples_with_errors": errors,
        "elapsed_seconds": None if first is None else last - first,
        "gpu": gpu,
        "process_baseline_RSS_KiB": rss[0] if rss else None,
        "process_peak_RSS_KiB": max(rss) if rss else None,
        "process_peak_HWM_KiB": max(hwm) if hwm else None,
        "system_baseline_used_KiB": system_used[0] if system_used else None,
        "system_peak_used_KiB": max(system_used) if system_used else None,
        "swap_peak_used_KiB": max(swap_used) if swap_used else None,
        "measurement_note": "GPU 为 nvidia-smi 全卡总占用观察峰值，基线取首个有效读数，离散采样可能漏掉瞬时峰值。/proc kB 按 KiB 记录，系统占用=MemTotal-MemAvailable；进程 VmHWM 是整个进程生命周期峰值。多个来源顺序读取，不是原子快照。",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--interval", type=float, default=0.2)
    parser.add_argument("--summary", type=Path, help="读取已有 JSONL 并输出汇总")
    args = parser.parse_args()
    if args.summary:
        with args.summary.open(encoding="utf-8") as stream:
            print(
                json.dumps(
                    summarize(json.loads(line) for line in stream if line.strip()),
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return
    if args.pid is None or args.pid <= 0 or args.output is None or args.interval <= 0:
        parser.error("采样需要 --pid 正整数、--output，以及大于 0 的 --interval")
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda _sig, _frame: stop.set())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        while not stop.is_set():
            start = time.monotonic()
            sample = collect(args.pid)
            stream.write(json.dumps(sample, ensure_ascii=False) + "\n")
            stream.flush()
            stop.wait(max(0, args.interval - (time.monotonic() - start)))


if __name__ == "__main__":
    main()
