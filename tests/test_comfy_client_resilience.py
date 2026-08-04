"""ComfyClient 面对服务端异常时的行为。

这些用例针对的失败模式在本项目里都不是理论可能：24 GB 显存跑 45 GB 权重，
ComfyUI 加载模型时长时间阻塞事件循环、系统内存打满被 OOM killer 杀掉、
用户中途换 `--lowvram` 重启，都是常态。客户端必须分得清「这一次轮询失败」
与「任务失败」，否则就是任务孤儿化或静默死等。
"""

import urllib.error
import urllib.request

import pytest

from minimax.comfy_client import ComfyClient, ComfyUnavailable
from minimax.h3_workflow import H3TextToVideo

_PROMPT_ID = "fd3aaae8-63d0-44bb-b1f3-2044fbc71c24"

_DONE_RECORD = {
    "status": {"completed": True, "status_str": "success"},
    "outputs": {"92": {"images": [{"filename": "out.mp4", "subfolder": "video"}]}},
}

_QUEUED = {"queue_running": [], "queue_pending": [[0, _PROMPT_ID]]}
_NOT_QUEUED = {"queue_running": [], "queue_pending": []}


def _url_error() -> ComfyUnavailable:
    """桩层面的「这次请求没成功」——真实 `_request` 已把各类底层故障归一成它。"""
    return ComfyUnavailable("connection refused")


# `_request` 必须归一的底层故障。三者都**不是** URLError 的子类，只捕 URLError
# 会让它们在最典型的场景下裸穿：urllib 仅把 h.request() 阶段的 OSError 包成
# URLError，getresponse() 阶段的读超时与连接重置原样抛出，json 解析另算。
_UNDERLYING_FAILURES = [
    pytest.param(TimeoutError("timed out"), id="read-timeout"),
    pytest.param(ConnectionResetError(104, "Connection reset by peer"), id="conn-reset"),
    pytest.param(urllib.error.URLError(ConnectionRefusedError(111, "refused")), id="conn-refused"),
]


class _FailingOpener:
    def __init__(self, exc):
        self._exc = exc

    def open(self, req, timeout=None):
        raise self._exc


class _JunkOpener:
    """返回 200 但响应体不是 JSON —— 反代插了错误页、或端口上是别的服务。"""

    class _Resp:
        def read(self):
            return b"<html>not json</html>"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def open(self, req, timeout=None):
        return self._Resp()


class _ScriptedClient(ComfyClient):
    """按 endpoint 分发预置报文的桩。

    按 path 分发而非单一队列，是因为轮询逻辑会穿插查 `/queue`，用单队列脚本
    就得预测实现的调用次序 —— 那样测试会绑死在实现细节上。
    """

    def __init__(self, history=(), queue=None, **kwargs):
        super().__init__(**kwargs)
        self._history = list(history)
        self._queue = list(queue) if queue is not None else None
        self.calls: list[str] = []
        self.interrupt_payloads: list[dict | None] = []

    def _request(self, path: str, payload: dict | None = None) -> dict:
        self.calls.append(path)
        if path == "/interrupt":
            self.interrupt_payloads.append(payload)
            return {}
        if path == "/queue":
            # 未显式给脚本时，默认「任务还在队列里」，让用例只关心 history 维度
            if self._queue is None:
                return _QUEUED
            item = self._queue.pop(0) if self._queue else _NOT_QUEUED
            if isinstance(item, Exception):
                raise item
            return item
        item = self._history.pop(0) if self._history else {}
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _fake_clock(monkeypatch):
    """让 sleep 推进一个假时钟。

    只把 sleep 变成 no-op 是不够的：`wait()` 的退出条件是时钟超过 deadline，
    no-op 的 sleep 会让循环以满速空转真实的 7200 秒（实测跑了 3 小时）。

    打的是**被测模块自己的名字绑定**（`minimax.comfy_client` 里由
    `from time import monotonic, sleep` 引入的两个名字），不是 stdlib `time` 模块的
    属性 —— 后者形如 `"minimax.comfy_client.time.sleep"`，会先取到 time 模块本身
    再往它身上写，等于冻结全进程的时钟，波及 pytest-timeout、xdist、日志时间戳。
    """
    clock = {"now": 0.0}
    monkeypatch.setattr("minimax.comfy_client.monotonic", lambda: clock["now"])
    monkeypatch.setattr(
        "minimax.comfy_client.sleep",
        lambda seconds: clock.__setitem__("now", clock["now"] + max(seconds, 1.0)),
    )


def test_fake_clock_does_not_leak_into_stdlib():
    """钉死上面 fixture 的作用域：全局时钟必须照常走。

    这条是防回归的 —— 一旦 patch 目标写回 `minimax.comfy_client.time.xxx`，
    stdlib 的 time.time() 会被冻结成 0，而症状会出现在别的、看起来毫不相干的地方。
    """
    import time as _stdlib_time

    assert _stdlib_time.time() > 1_600_000_000
    assert _stdlib_time.monotonic() > 0


class TestRequestNormalizesFailures:
    """`_request` 是唯一的网络交界面，各类底层故障必须在这里归一。

    上层的 `submit` / `wait` / `_looks_vanished` 都只认一种异常类型；归一没做全，
    上层再怎么 try 也接不住 —— 这正是第一版修复失效的原因。
    """

    @pytest.mark.parametrize("exc", _UNDERLYING_FAILURES)
    def test_transport_failures_become_comfy_unavailable(self, monkeypatch, exc):
        monkeypatch.setattr(urllib.request, "build_opener", lambda *a: _FailingOpener(exc))

        with pytest.raises(ComfyUnavailable):
            ComfyClient()._request("/queue")

    def test_non_json_response_becomes_comfy_unavailable(self, monkeypatch):
        monkeypatch.setattr(urllib.request, "build_opener", lambda *a: _JunkOpener())

        with pytest.raises(ComfyUnavailable):
            ComfyClient()._request("/queue")

    def test_http_error_still_propagates_for_body_reading(self, monkeypatch):
        """4xx/5xx 必须原样抛出：ComfyUI 把节点校验错误放在响应体里，
        归一成 ComfyUnavailable 会把这份唯一的诊断信息丢掉。

        HTTPError 是 OSError 的子类，写成 `except OSError` 会顺手把它吃掉。
        """
        err = urllib.error.HTTPError("u", 400, "Bad Request", {}, None)
        monkeypatch.setattr(urllib.request, "build_opener", lambda *a: _FailingOpener(err))

        with pytest.raises(urllib.error.HTTPError):
            ComfyClient()._request("/prompt", {})


class TestSubmitErrors:
    @pytest.mark.parametrize("exc", _UNDERLYING_FAILURES)
    def test_all_transport_failures_get_actionable_message(self, monkeypatch, exc):
        """不只「服务没起」——服务起着但还在加载模型（连接成功、响应超时）
        同样要给出可操作的提示，而不是裸 traceback。
        """
        monkeypatch.setattr(urllib.request, "build_opener", lambda *a: _FailingOpener(exc))

        with pytest.raises(RuntimeError, match="连不上 ComfyUI"):
            ComfyClient().submit(H3TextToVideo(prompt="x").build())

    def test_connection_refused_gets_actionable_message(self):
        """ComfyUI 没启动是最高频的失败路径（t2v.py 的唯一前置条件）。

        urllib 的裸 URLError 对用户毫无指导意义，必须包成能告诉他去干什么的错误。
        注意 HTTPError 是 URLError 的子类、反之不成立，所以只捕 HTTPError 接不住这条。
        """
        client = _ScriptedClient(history=[_url_error()])

        with pytest.raises(RuntimeError, match="连不上 ComfyUI"):
            client.submit(H3TextToVideo(prompt="x").build())

    def test_connection_error_message_mentions_start_script(self):
        """错误信息里要指出怎么起服务，否则用户还得去翻文档。"""
        client = _ScriptedClient(history=[_url_error()])

        with pytest.raises(RuntimeError, match="run_comfyui"):
            client.submit(H3TextToVideo(prompt="x").build())


class TestPollResilience:
    def test_transient_failure_does_not_abort_the_wait(self):
        """轮询期间的一次网络抖动不等于任务失败。

        ComfyUI 加载 25 GB text encoder 时会长时间占住事件循环，单次请求超时是
        高概率事件；此时任务在服务端跑得好好的，客户端却退出，任务就孤儿化了
        （prompt_id 只打印过一次，没有重新接管的入口）。
        """
        client = _ScriptedClient(history=[_url_error(), _url_error(), {_PROMPT_ID: _DONE_RECORD}])

        assert client.wait(_PROMPT_ID, poll_interval=1) is _DONE_RECORD

    def test_gives_up_after_consecutive_failures(self):
        """但也不能无限容忍 —— 连续失败到阈值必须报错退出。"""
        client = _ScriptedClient(history=[_url_error() for _ in range(20)], max_poll_failures=3)

        with pytest.raises(RuntimeError, match="连续"):
            client.wait(_PROMPT_ID, poll_interval=1)

        assert client.calls.count(f"/history/{_PROMPT_ID}") == 3

    def test_failure_counter_resets_after_success(self):
        """间歇性抖动不该累积成「连续失败」——成功一次就该清零。"""
        client = _ScriptedClient(
            history=[
                _url_error(),
                _url_error(),
                {},
                _url_error(),
                _url_error(),
                {_PROMPT_ID: _DONE_RECORD},
            ],
            max_poll_failures=3,
        )

        assert client.wait(_PROMPT_ID, poll_interval=1) is _DONE_RECORD


class TestServerGoneDetection:
    def test_detects_prompt_vanished_from_queue_and_history(self):
        """任务既不在 history 也不在 queue，说明 ComfyUI 重启过或队列被清空。

        /history 是纯内存态，进程被 OOM killer 杀掉后重启即清空，该 id 永远不会
        再出现。把「查不到」一律当成「还在排队」，就会安静地死等满 7200 秒。
        """
        client = _ScriptedClient(history=[{}] * 10, queue=[_NOT_QUEUED] * 10)

        with pytest.raises(RuntimeError, match="队列"):
            client.wait(_PROMPT_ID, poll_interval=1)

    def test_still_waits_while_task_is_queued(self):
        """任务确实在队列里排着时必须继续等，不能误判成丢失。"""
        client = _ScriptedClient(
            history=[{}, {}, {}, {_PROMPT_ID: _DONE_RECORD}],
            queue=[_QUEUED] * 4,
        )

        assert client.wait(_PROMPT_ID, poll_interval=1) is _DONE_RECORD

    def test_queue_unreachable_is_not_treated_as_vanished(self):
        """查不了队列 ≠ 任务没了 —— 那只是又一次网络故障，交给失败计数去管。"""
        client = _ScriptedClient(
            history=[{}, {}, {_PROMPT_ID: _DONE_RECORD}],
            queue=[_url_error(), _url_error()],
        )

        assert client.wait(_PROMPT_ID, poll_interval=1) is _DONE_RECORD


class TestCancellation:
    def test_timeout_interrupts_server_side_task(self):
        """超时的语义是「我不要这个结果了」，服务端不该继续烧 GPU。

        不发 interrupt 的话，用户改小参数重跑会排在旧任务后面，或两份峰值叠加
        直接 OOM —— 现象是「改小了反而更卡」，真因却在上一次的超时。
        """
        client = _ScriptedClient(history=[{}] * 50)

        with pytest.raises(TimeoutError):
            client.wait(_PROMPT_ID, poll_interval=1, timeout=5)

        assert "/interrupt" in client.calls

    def test_interrupt_targets_this_prompt_only(self):
        """必须按 prompt_id 精确中断，不能发全局中断。

        ComfyUI 的 /interrupt 不带 prompt_id 时是**全局中断**，会打断当时正在跑的
        任何任务（源码 server.py `post_interrupt`：无 id 则直接 `interrupt_processing()`）；
        带 id 时只中断匹配的运行中任务，不匹配就安全跳过。我们只该取消自己的任务。
        """
        client = _ScriptedClient(history=[{}] * 50)

        with pytest.raises(TimeoutError):
            client.wait(_PROMPT_ID, poll_interval=1, timeout=5)

        assert client.interrupt_payloads == [{"prompt_id": _PROMPT_ID}]

    def test_interrupt_failure_does_not_mask_timeout(self):
        """interrupt 是 best-effort：它自己失败了也不能把 TimeoutError 吃掉。"""

        class _InterruptFails(_ScriptedClient):
            def _request(self, path, payload=None):
                if path == "/interrupt":
                    self.calls.append(path)
                    raise _url_error()
                return super()._request(path, payload)

        client = _InterruptFails(history=[{}] * 50)

        with pytest.raises(TimeoutError):
            client.wait(_PROMPT_ID, poll_interval=1, timeout=5)

    def test_wait_terminates_promptly_under_fake_clock(self):
        """防御用例：确保超时路径真的靠时钟退出，不会空转。

        这条钉死的是上面 fake clock 的前提 —— 一旦 wait() 改成不经 sleep 推进
        时间的写法，这条会挂在测试超时上，而不是让全套测试悄悄跑几个小时。
        """
        client = _ScriptedClient(history=[{}] * 1000)

        with pytest.raises(TimeoutError):
            client.wait(_PROMPT_ID, poll_interval=60, timeout=600)

        assert client.calls.count(f"/history/{_PROMPT_ID}") <= 12
