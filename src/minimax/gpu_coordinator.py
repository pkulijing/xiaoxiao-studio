"""GPU 运行时之间的预约、缓存让出和释放结果；不调度运行时内部任务。"""

import threading
import time
from contextlib import contextmanager, suppress
from functools import wraps


class GpuBusyError(ValueError):
    """已确认资源仍被占用，可等待后重试。"""


class GpuUnavailableError(ValueError):
    """资源状态未知或释放失败，须先核对。"""


class GpuReleaseError(RuntimeError):
    """资源让出未得到确认。"""


def gpu_operation(method):
    """覆盖校验到任务注册的整个区间；嵌套入口复用同一次预约。"""

    @wraps(method)
    def wrapped(self, *args, **kwargs):
        service = getattr(self, "service", self)
        # 已登记的提交是幂等读取，不等待另一个线程的网络提交或释放。
        if method.__name__ in {"submit", "_submit_now"} or (
            method.__name__ == "start" and type(self).__name__ == "AvatarChat"
        ):
            payload = args[0] if args else kwargs.get("payload", {})
            if isinstance(payload, dict) and isinstance(payload.get("id"), str):
                try:
                    return service.get_job(payload["id"])
                except KeyError:
                    pass
        with service.gpu.operation(method.__name__):
            return method(self, *args, **kwargs)

    return wrapped


class GpuCoordinator:
    def __init__(self, backends, *, clock=time.monotonic, idle_seconds=300):
        self.backends = backends
        self.clock, self.idle_seconds = clock, idle_seconds
        self._transition = threading.RLock()
        self._lock = threading.RLock()
        self._local = threading.local()
        self._generation = 0
        self._phase = None
        self._errors = {}
        self._idle_since = {}
        self._last_release = None

    @contextmanager
    def operation(self, action):
        if not self._transition.acquire(blocking=False):
            raise GpuBusyError("GPU正在协调提交或释放，请稍后重试")
        nested = getattr(self._local, "depth", 0)
        self._local.depth = nested + 1
        if not nested:
            with self._lock:
                self._generation += 1
                self._phase = "reserving" if action != "release" else "releasing"
        try:
            yield
        finally:
            self._local.depth -= 1
            if not nested:
                with self._lock:
                    self._phase = None
            self._transition.release()

    def _observe(self, submitting=()):
        observed = {}
        for name, backend in self.backends.items():
            try:
                result = (
                    backend.admission()
                    if name in submitting and hasattr(backend, "admission")
                    else backend.snapshot()
                )
                if result.get("state") not in {
                    "idle",
                    "cached",
                    "running",
                    "unknown",
                    "release_failed",
                }:
                    raise ValueError("运行时状态无效")
                observed[name] = {"runtime": name, **result}
            except Exception as error:
                observed[name] = {"runtime": name, "state": "unknown", "error": str(error)[:500]}
        return observed

    def used(self, runtimes):
        # 预约/恢复也算使用，不能依赖轮询恰好观察到短任务的running阶段。
        with self._lock:
            for runtime in runtimes:
                self._idle_since.pop(runtime, None)

    def fail(self, runtime, error):
        with self._lock:
            self._errors[runtime] = str(error)[:500]

    def snapshot(self):
        observed = self._observe()
        with self._lock:
            for name, error in self._errors.items():
                observed[name].update(state="release_failed", error=error)
            states = {item["state"] for item in observed.values()}
            state = self._phase or next(
                (s for s in ("release_failed", "unknown", "running", "cached") if s in states),
                "idle",
            )
            return {
                "state": state,
                "generation": self._generation,
                "observed_at": self.clock(),
                "idle_seconds": self.idle_seconds,
                "backends": list(observed.values()),
                "last_release": self._last_release,
            }

    def prepare(self, runtimes):
        """预约内调用；同一运行时可排队，其它运行时只有缓存可被让出。"""
        if not getattr(self._local, "depth", 0):
            raise RuntimeError("GPU资源申请必须位于提交预约中")
        observed = self._observe(submitting=runtimes)
        with self._lock:
            if self._errors:
                raise GpuUnavailableError("上次GPU资源释放失败，请先在GPU状态中重试释放")
        for name, item in observed.items():
            if item["state"] in {"unknown", "release_failed"}:
                raise GpuUnavailableError(item.get("error") or f"{name} GPU状态未知，请稍后重试")
            if item["state"] == "running" and (name not in runtimes or item.get("exclusive")):
                raise GpuBusyError(
                    f"{item.get('owner') or name}正在使用GPU（已有生成任务或对话），请先完成或结束"
                )
        for name, item in observed.items():
            if item["state"] == "cached" and (
                name not in runtimes or name in {"voice", "live", "avatar"}
            ):
                self._release_one(name)
        self.used(runtimes)

    def _release_one(self, name):
        with self._lock:
            previous_phase = self._phase
            self._phase = "releasing"
        try:
            self.backends[name].release()
            result = self.backends[name].snapshot()
            if result.get("state") != "idle":
                raise RuntimeError(f"{name}释放尚未确认：{result.get('state', 'unknown')}")
        except Exception as error:
            with self._lock:
                self._errors[name] = str(error)[:500]
                self._last_release = {"runtime": name, "state": "failed", "error": str(error)[:500]}
            raise GpuReleaseError(f"GPU资源释放失败：{error}") from error
        else:
            with self._lock:
                self._errors.pop(name, None)
                self._idle_since.pop(name, None)
                self._last_release = {"runtime": name, "state": "confirmed"}
        finally:
            with self._lock:
                self._phase = previous_phase

    def release(self):
        with self.operation("release"):
            observed = self._observe()
            # 先整体检查，不能释放一部分之后才发现另一个运行时正在计算。
            for item in observed.values():
                if item["state"] in {"running", "unknown"}:
                    raise ValueError(
                        item.get("error")
                        or f"{item.get('owner') or item['runtime']}有运行中的任务或状态未知，未释放资源"
                    )
            for name, item in observed.items():
                if item["state"] != "idle" or name in self._errors:
                    self._release_one(name)
        return self.snapshot()

    def tick(self):
        observed = self._observe()
        now = self.clock()
        with self._lock:
            if self._phase or self._errors:
                return
            for name, item in observed.items():
                if item["state"] == "cached":
                    self._idle_since.setdefault(name, now)
                else:
                    self._idle_since.pop(name, None)
            expired = any(now - start >= self.idle_seconds for start in self._idle_since.values())
        if expired and all(item["state"] in {"idle", "cached"} for item in observed.values()):
            # 提交已先取得预约，或释放失败已留在状态接口，不中止主站轮询。
            with suppress(ValueError, RuntimeError):
                self.release()
