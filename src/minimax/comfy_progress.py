"""只读订阅 ComfyUI 原生事件，提供当前阶段的尽力而为进度快照。"""

import asyncio
import json
import logging
import math
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException


class ComfyProgress:
    ACTIVE = {"submitting", "queued", "running", "unknown"}

    def __init__(self, url, *, clock=time.time, max_jobs=128):
        parts = urlsplit(url)
        self.url = urlunsplit(
            (
                "wss" if parts.scheme == "https" else "ws",
                parts.netloc,
                parts.path.rstrip("/") + "/ws",
                "",
                "",
            )
        )
        self.clock = clock
        self.max_jobs = max_jobs
        self.lock = threading.Lock()
        self.connected = False
        self.generation = 0
        self.entries = OrderedDict()

    def set_connected(self, connected):
        with self.lock:
            if connected:
                self.generation += 1
            self.connected = connected

    def discard(self, job_id):
        with self.lock:
            self.entries.pop(job_id, None)

    @staticmethod
    def _counter(value, maximum):
        return (
            type(value) in (int, float)
            and type(maximum) in (int, float)
            and math.isfinite(value)
            and math.isfinite(maximum)
            and maximum > 0
            and 0 <= value <= maximum
        )

    def consume(self, event):
        if not isinstance(event, dict) or not isinstance(event.get("data"), dict):
            return
        kind, data = event.get("type"), event["data"]
        job_id = data.get("prompt_id")
        if not isinstance(job_id, str) or not job_id or len(job_id) > 128:
            return
        if kind not in {"execution_start", "executing", "progress", "progress_state"}:
            return
        node = data.get("node")
        value, maximum = None, None
        finished = set()
        if kind == "progress_state":
            nodes = data.get("nodes")
            if not isinstance(nodes, dict):
                return
            running = []
            for key, state in nodes.items():
                if not isinstance(state, dict):
                    continue
                if state.get("state") == "finished":
                    finished.add(key)
                elif state.get("state") == "running":
                    running.append((key, state))
            if not running:
                return
            node, state = running[-1]
            # 注册表默认 0/1 只是节点启动占位；真正的单步计数由 progress 事件提供。
            if self._counter(state.get("value"), state.get("max")) and state["max"] > 1:
                value, maximum = state["value"], state["max"]
        elif kind == "progress":
            if not self._counter(data.get("value"), data.get("max")):
                return
            value, maximum = data["value"], data["max"]
        if node is not None and (not isinstance(node, str) or len(node) > 256):
            return
        if kind in {"progress", "progress_state"} and node is None:
            return

        with self.lock:
            previous = self.entries.get(job_id)
            if kind == "execution_start":
                previous = None
            done = set(previous["done"]) if previous else set()
            done.update(finished)
            if previous and node != previous["node"] and previous["node"] is not None:
                done.add(previous["node"])
            if node in done:
                return
            if previous and node == previous["node"]:
                if value is None:
                    value, maximum = previous["value"], previous["max"]
                elif (
                    maximum == previous["max"]
                    and previous["value"] is not None
                    and value < previous["value"]
                ):
                    return
            self.entries[job_id] = {
                "node": node,
                "value": value,
                "max": maximum,
                "done": done,
                "finalizing": kind == "executing" and node is None,
                "updated_at": datetime.fromtimestamp(self.clock(), UTC).isoformat(),
                "generation": self.generation,
            }
            self.entries.move_to_end(job_id)
            while len(self.entries) > self.max_jobs:
                self.entries.popitem(last=False)

    @staticmethod
    def _phase(class_type):
        if class_type in {
            "TextEncodeAceStepAudio1.5",
            "MiniMaxMusic3TextEncode",
            "YuE2GenerateABC",
            "YuE2GenerateMusic",
            "MinimaxHeartMuLa",
        }:
            return "music_planning"
        if class_type == "MinimaxSaveAudio":
            return "saving"
        if "Sampler" in class_type and class_type not in {"KSamplerSelect"}:
            return "sampling"
        if "Decode" in class_type:
            return "decoding"
        if class_type.startswith(("Save", "CreateVideo")):
            return "saving"
        if "Loader" in class_type or class_type.startswith("Load"):
            return "loading"
        return "processing"

    def snapshot(self, job):
        if job.get("workflow") == "live_avatar":
            return None
        if (
            job["status"] not in self.ACTIVE
            or job.get("hidden")
            or (job["workflow"] == "lip_sync" and job.get("lip_sync_model") != "h3")
        ):
            return None
        if job["workflow"] == "long_video" or (
            job["workflow"] in {"video_head_swap", "video_motion_transfer"} and job.get("segments")
        ):
            try:
                segment = job["segments"][job["current_index"]]
                job = {**job, "id": segment["backend_id"]}
            except (KeyError, IndexError, TypeError):
                return None
        with self.lock:
            entry = self.entries.get(job["id"])
            connection = "reconnecting" if not self.connected else "syncing"
            result = {
                "phase": "waiting",
                "value": None,
                "max": None,
                "updated_at": None,
                "connection": connection,
            }
            if not entry:
                return result
            graph_node = job.get("graph", {}).get(entry["node"])
            if not graph_node and not entry["finalizing"]:
                return result
            result.update(
                phase="finalizing"
                if entry["finalizing"]
                else self._phase(graph_node["class_type"]),
                value=entry["value"],
                max=entry["max"],
                updated_at=entry["updated_at"],
                connection="connected"
                if self.connected and entry["generation"] == self.generation
                else connection,
            )
            return result

    async def run(self, *, retry_delay=1.0):
        delay = retry_delay
        try:
            while True:
                try:
                    async with connect(
                        self.url,
                        proxy=None,
                        open_timeout=5,
                        close_timeout=1,
                        max_size=4 * 1024 * 1024,
                        max_queue=8,
                    ) as websocket:
                        self.set_connected(True)
                        delay = retry_delay
                        async for message in websocket:
                            if not isinstance(message, str):
                                continue
                            with suppress(ValueError, TypeError):
                                self.consume(json.loads(message))
                except (OSError, WebSocketException, TimeoutError) as exc:
                    logging.debug("ComfyUI 进度连接不可用：%s", exc)
                finally:
                    self.set_connected(False)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        finally:
            self.set_connected(False)
