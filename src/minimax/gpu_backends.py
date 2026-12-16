"""运行时探测与释放适配：只管理本运行时，返回可核验的完成结果。"""

import time
from contextlib import nullcontext


class ComfyGpuBackend:
    def __init__(
        self,
        gateway,
        *,
        active,
        exclusive=lambda: False,
        clock=time.monotonic,
        wait=time.sleep,
        timeout=15,
    ):
        self.gateway, self.active, self.exclusive = gateway, active, exclusive
        self.clock, self.wait, self.timeout = clock, wait, timeout

    def admission(self):
        # 同一ComfyUI的普通任务排队由原生/prompt负责，不做额外网络预检。
        # 分段流水线的整个生命周期保持独占，不能在片段间插入普通任务。
        exclusive = self.exclusive()
        return {
            "state": "running" if exclusive else "idle",
            "exclusive": exclusive,
            "owner": "长视频或H3对口型",
        }

    def _busy(self):
        queue = self.gateway.request("GET", "/queue")
        if not isinstance(queue, dict) or any(
            not isinstance(queue.get(key), list) for key in ("queue_running", "queue_pending")
        ):
            raise ValueError("ComfyUI队列状态无效，未释放模型")
        return bool(queue["queue_running"] or queue["queue_pending"] or self.active())

    def snapshot(self):
        if self._busy():
            return {"state": "running", "owner": "ComfyUI任务或待执行工作流"}
        try:
            probe = self.gateway.request("GET", "/minimax/gpu")
        except Exception as error:
            raise ValueError("无法确认ComfyUI缓存状态；请检查GPU状态扩展是否已加载") from error
        if (
            not isinstance(probe, dict)
            or any(
                type(probe.get(key)) is not int or probe[key] < 0
                for key in (
                    "cached_models",
                    "reserved_bytes",
                    "allocated_bytes",
                    "free_bytes",
                    "total_bytes",
                )
            )
            or probe.get("allocator_backend") not in {"native", "cudaMallocAsync", "cpu"}
            or type(probe.get("release_pending")) is not bool
        ):
            raise ValueError("ComfyUI GPU状态扩展响应无效")
        # cudaMallocAsync 的池和 cuBLAS workspace 可在模型卸载后继续占用显存；
        # allocated/reserved 不是可卸载模型的计数。异步 allocator 以原生模型清空和
        # /free 标志处理完毕确认卸载，显存预算仍由下一个运行时实际检查。
        pool_cached = probe["reserved_bytes"] if probe["allocator_backend"] == "native" else 0
        cached = probe["cached_models"] or pool_cached or probe["release_pending"]
        return {"state": "cached" if cached else "idle", "owner": "ComfyUI", **probe}

    def release(self):
        if self._busy():
            raise ValueError("ComfyUI正在执行或等待任务，未释放模型")
        # 复用原生异步卸载，不从HTTP线程直接操作模型或CUDA。
        self.gateway.request("POST", "/free", {"unload_models": True, "free_memory": True})
        deadline = self.clock() + self.timeout
        while True:
            state = self.snapshot()
            if state["state"] == "idle":
                return
            if state["state"] == "running":
                raise ValueError("ComfyUI出现新任务，释放未确认；请等待任务完成后重试")
            if self.clock() >= deadline:
                raise RuntimeError("ComfyUI已受理释放请求，但超时仍未确认缓存释放")
            self.wait(0.2)


class WorkerGpuBackend:
    def __init__(self, controller, *, owner, release):
        self.controller, self.owner, self._release = controller, owner, release

    @staticmethod
    def _processes(controller):
        if controller is None:
            return []
        runner = vars(controller).get("_runner") or vars(controller).get("runner")
        if runner is None:
            return []
        lock = getattr(runner, "_lock", None) or getattr(runner, "lock", None)
        with lock if lock is not None else nullcontext():
            processes = list(getattr(runner, "_processes", ()))
            if process := vars(runner).get("_worker"):
                processes.append(process)
            processes.extend(
                worker.process
                for worker in getattr(runner, "workers", ())
                if getattr(worker, "process", None) is not None
            )
        images = getattr(controller, "images", None)
        backend = getattr(images, "backend", None)
        if process := getattr(backend, "process", None):
            processes.append(process)
        return processes

    def snapshot(self):
        controller = self.controller()
        if controller is None:
            return {"state": "idle", "owner": self.owner}
        error = getattr(controller, "cleanup_error", None)
        if error:
            return {"state": "release_failed", "owner": self.owner, "error": error}
        # 不读取会隐式创建runner的property；启动/停止区间以任务线程为准。
        thread = getattr(controller, "thread", None)
        busy = thread.is_alive() if thread is not None else getattr(controller, "busy", False)
        if busy:
            return {"state": "running", "owner": self.owner}
        cached = any(process.poll() is None for process in self._processes(controller))
        return {"state": "cached" if cached else "idle", "owner": self.owner}

    def release(self):
        controller = self.controller()
        thread = getattr(controller, "thread", None)
        busy = thread.is_alive() if thread is not None else getattr(controller, "busy", False)
        if busy:
            raise ValueError(f"{self.owner}正在运行，未释放资源")
        self._release()
        if any(process.poll() is None for process in self._processes(controller)):
            raise RuntimeError(f"{self.owner}模型进程尚未退出")
        if controller is not None and hasattr(controller, "cleanup_error"):
            controller.cleanup_error = None


class VoiceGpuBackend(WorkerGpuBackend):
    def snapshot(self):
        call = self.controller()
        result = super().snapshot()
        if call is not None and result["state"] == "running":
            with call.lock:
                if not call.attached and not call.image_running():
                    result["state"] = "cached"
        return result

    def release(self):
        call = self.controller()
        if call is not None and call.thread.is_alive():
            with call.lock:
                if call.attached or call.image_running():
                    raise ValueError("原对话仍连接或图片仍在生成，请先结束当前运行")
                call.end(preserve=True)
            # close/wait不得持有数据库锁或call.lock。
            call.runner.close()
            call.wait()
            if call.cleanup_error:
                raise RuntimeError("通话资源释放失败：" + call.cleanup_error)
        super().release()


def service_backends(service):
    def comfy_active():
        with service.lock:
            return (
                any(
                    job["workflow"] not in {"voice_chat", "avatar_chat", "live_avatar"}
                    and not (
                        job["workflow"] == "lip_sync" and job.get("lip_sync_model", "soulx") != "h3"
                    )
                    for job in service.active_jobs()
                )
                or service.long_video.busy
                or service.segmented_head_swap.busy
                or service.segmented_motion_transfer.busy
                or service.lip_sync.h3.busy
            )

    def release_voice():
        call = service.voice_calls.current
        if call is None:
            return
        if call.images:
            call.images.close()
        call.runner.close()
        recognition = call.recognition.thread
        if recognition.ident is not None and recognition.is_alive():
            raise RuntimeError("语音识别线程尚未退出，释放未确认")

    return {
        "comfy": ComfyGpuBackend(
            service.gateway,
            active=comfy_active,
            exclusive=lambda: (
                service.long_video.busy
                or service.segmented_head_swap.busy
                or service.segmented_motion_transfer.busy
                or service.lip_sync.h3.busy
            ),
        ),
        "soulx": WorkerGpuBackend(
            lambda: service.lip_sync, owner="SoulX对口型", release=service.lip_sync.release_local
        ),
        "live": WorkerGpuBackend(
            lambda: service.live_avatar,
            owner="持续口播",
            release=lambda: service.live_avatar._runner and service.live_avatar._runner.close(),
        ),
        "avatar": WorkerGpuBackend(
            lambda: service.avatar_chat,
            owner="数字人对话",
            release=lambda: service.avatar_chat._runner and service.avatar_chat._runner.close(),
        ),
        "voice": VoiceGpuBackend(
            lambda: service.voice_calls.current, owner="语音会话或图片生成", release=release_voice
        ),
    }
