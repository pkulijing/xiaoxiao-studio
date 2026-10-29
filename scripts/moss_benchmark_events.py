"""在提交前连接 WebSocket，保存 ComfyUI 节点事件并估算节点 walltime。"""

import argparse
import asyncio
import importlib.util
import json
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path


def load_benchmark():
    spec = importlib.util.spec_from_file_location(
        "moss_benchmark", Path(__file__).with_name("moss_benchmark.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EventClient:
    def __init__(self, client, client_id):
        self.client = client
        self.client_id = client_id

    def json(self, method, path, payload=None):
        if method == "POST" and path == "/prompt":
            payload["client_id"] = self.client_id
        return self.client.json(method, path, payload)

    def binary(self, path):
        return self.client.binary(path)


def summarize_events(events):
    cached = set()
    durations = {}
    current = None
    started = None
    for record in events:
        event = record.get("event", {})
        data = event.get("data", {})
        if event.get("type") == "execution_cached":
            cached.update(str(node) for node in data.get("nodes", []))
        if event.get("type") == "executing":
            now = record["monotonic_seconds"]
            if current is not None:
                durations[current] = durations.get(current, 0) + now - started
            current = str(data["node"]) if data.get("node") is not None else None
            started = now
    return {
        "cached_nodes": sorted(cached),
        "node_wall_seconds": durations,
        "unfinished_node": current,
        "measurement_note": "executing 到下一个 executing 的客户端接收间隔，含调度和事件传输。缓存节点不计为零耗时。节点1/2/3是权重CPU构建/映射；实际GPU加载分散在编码和采样节点。节点7含GPU加载/初始化，不等于纯采样。最后节点若无后续executing，保持未完成，不伪造时长。",
    }


async def capture_run(runner, connect, output, group, seed, run_id, **kwargs):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    pending = output / f"{run_id}.events.pending.jsonl"
    directory = output / run_id
    records = []
    ws = None
    consumer = None
    worker = None
    cancel_event = threading.Event()
    try:
        with pending.open("x", encoding="utf-8") as stream:

            def record_error(source, error):
                record = {
                    "monotonic_seconds": time.monotonic(),
                    "walltime_utc": datetime.now(UTC).isoformat(),
                    source: str(error),
                }
                records.append(record)
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                stream.flush()

            async def consume():
                async for message in ws:
                    kind = getattr(message.type, "name", str(message.type))
                    if kind != "TEXT":
                        continue
                    record = {
                        "monotonic_seconds": time.monotonic(),
                        "walltime_utc": datetime.now(UTC).isoformat(),
                    }
                    try:
                        record["event"] = json.loads(message.data)
                    except (ValueError, TypeError):
                        record["raw_text"] = str(message.data)
                    records.append(record)
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                    stream.flush()

            try:
                ws = await connect()
                consumer = asyncio.create_task(consume())
                await asyncio.sleep(0)
                worker = asyncio.create_task(
                    asyncio.to_thread(
                        runner.run, group, seed, run_id, cancel_event=cancel_event, **kwargs
                    )
                )
                while not worker.done():
                    await asyncio.sleep(0.1)
                result = await worker
                await asyncio.sleep(0.1)
            except asyncio.CancelledError:
                # asyncio 取消不会终止线程；协作停止并收敛本地等待，不调用服务端 interrupt。
                cancel_event.set()
                while worker is not None and not worker.done():
                    try:
                        await asyncio.sleep(0.05)
                    except asyncio.CancelledError:
                        cancel_event.set()
                if worker is not None and not worker.cancelled():
                    try:
                        worker.result()
                    except Exception as error:
                        record_error("worker_error", error)
                record_error(
                    "local_wait_cancelled",
                    "已停止本地等待，未取消服务端 GPU 任务；进行中的 HTTP 操作仍须等待 socket 超时，默认 60 秒，非整次 HTTP 硬时限。",
                )
                raise
            finally:
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception as error:
                        record_error("websocket_close_error", error)
                if consumer is not None:
                    consumer.cancel()
                    try:
                        await consumer
                    except asyncio.CancelledError:
                        pass
                    except Exception as error:
                        record_error("websocket_error", error)
    finally:
        if directory.exists() and pending.exists():
            pending.rename(directory / "events.jsonl")
            (directory / "events_summary.json").write_text(
                json.dumps(summarize_events(records), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        request_path = directory / "request.json"
        if request_path.exists() and hasattr(runner, "client"):
            request = json.loads(request_path.read_text(encoding="utf-8"))
            request["client_id"] = runner.client.client_id
            request_path.write_text(
                json.dumps(request, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    return result


async def execute(args):
    import aiohttp

    benchmark = load_benchmark()
    async with aiohttp.ClientSession() as session:
        for group in args.groups:
            for seed in args.seeds:
                client_id = str(uuid.uuid4())
                client = EventClient(benchmark.ComfyHttp(args.url), client_id)
                runner = benchmark.BenchmarkRunner(client, args.output, timeout=args.timeout)
                run_id = (
                    f"{group}-seed{seed}-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
                )
                ws_url = (
                    args.url.rstrip("/")
                    .replace("https://", "wss://", 1)
                    .replace("http://", "ws://", 1)
                    + f"/ws?clientId={client_id}"
                )

                async def connect(url=ws_url):
                    return await session.ws_connect(
                        url, heartbeat=30, max_msg_size=16 * 1024 * 1024
                    )

                result = await capture_run(
                    runner,
                    connect,
                    args.output,
                    group,
                    seed,
                    run_id,
                    text_device=args.text_device,
                    tiled=args.tiled,
                )
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if result["status"] != "success":
                    raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8188")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--groups", nargs="+", choices=list("ABC"), default=list("AB"))
    parser.add_argument(
        "--seeds", type=int, nargs="+", choices=(42, 123, 2026), default=(42, 123, 2026)
    )
    parser.add_argument("--text-device", choices=["default", "cpu"], default="default")
    parser.add_argument("--tiled", action="store_true")
    parser.add_argument("--timeout", type=float, default=7200)
    asyncio.run(execute(parser.parse_args()))


if __name__ == "__main__":
    main()
