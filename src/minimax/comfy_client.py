"""与本地 ComfyUI 实例通信的最小客户端。

ComfyUI 的 UI 工作流（configs/workflows/*.json）是给前端画布用的格式，带 subgraph
与 link 表；而 /prompt 接口只吃扁平的 API 格式。这里不做 UI→API 的通用转换（那是
前端 JS 的职责），而是直接按 API 格式构造 H3 的工作流。
"""

import contextlib
import json
import urllib.error
import urllib.request
from time import monotonic, sleep

# 连续几次查不到任务（history 与 queue 都没有）才判定服务端已丢失它。留几次宽限是
# 因为刚提交那一刻存在短暂窗口：任务已受理但尚未出现在队列快照里。
_MISSING_GRACE = 3


class ComfyUnavailable(RuntimeError):
    """这一次与 ComfyUI 的通信没成功（连不上、超时、响应不可解析）。

    存在的意义是把「请求失败」收敛成**一种**异常。urllib 的分层非常反直觉：只有
    `h.request()` 阶段的 `OSError` 会被包成 `URLError`，`getresponse()` 阶段的读超时
    与连接重置**原样抛出**（`TimeoutError` / `ConnectionResetError`），响应体解析失败
    又是 `JSONDecodeError` —— 三者都不是 `URLError` 的子类。上层若只捕 `URLError`，
    在「服务端在监听但阻塞住了」这个最典型的场景下会直接裸穿。
    """


class ComfyClient:
    """按 API 格式向 ComfyUI 提交工作流并等待结果。

    轮询要分清三件事，塌缩成一个二值判断就会出事：**这一次请求成功了吗**、
    **任务处于什么状态**、**服务端还活着吗**。本项目 24 GB 显存跑 45 GB 权重，
    加载期阻塞、OOM 被杀、中途换档重启都是常态，三者必须分别处理。
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8188",
        timeout: float = 30.0,
        max_poll_failures: int = 5,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_poll_failures = max_poll_failures

    def _request(self, path: str, payload: dict | None = None) -> dict:
        """发一次请求。传输层与解析层的失败一律归一成 ComfyUnavailable。

        `HTTPError` 例外，原样抛出 —— ComfyUI 把节点校验错误放在 4xx 的响应体里，
        那是唯一的诊断信息，归一掉就没了。它是 `OSError` 的子类，所以必须抢在
        `except OSError` 之前重新抛出。
        """
        url = f"{self.base_url}{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        req = urllib.request.Request(url, data=data, headers=headers)
        # 本地回环地址，绕开环境里的 http_proxy —— 否则请求会被代理吞掉。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=self.timeout) as resp:
                body = resp.read()
        except urllib.error.HTTPError:
            raise
        except OSError as exc:
            raise ComfyUnavailable(f"请求 {path} 失败：{exc}") from exc

        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise ComfyUnavailable(f"{path} 返回的不是 JSON：{body[:200]!r}") from exc

    def submit(self, workflow: dict) -> str:
        """提交工作流，返回 prompt_id。"""
        try:
            result = self._request("/prompt", {"prompt": workflow})
        except urllib.error.HTTPError as exc:
            # ComfyUI 把节点校验错误放在 4xx 响应体里，不读出来就只能看到一个 400。
            raise RuntimeError(f"提交被拒绝: {exc.read().decode(errors='replace')}") from exc
        except ComfyUnavailable as exc:
            # 「服务没起」与「服务起着但仍在加载模型」都会走到这里，裸异常对用户
            # 没有指导意义。
            raise RuntimeError(
                f"连不上 ComfyUI（{self.base_url}）：{exc}。"
                "请先运行 scripts/run_comfyui.sh 启动服务，若已启动则等它加载完成。"
            ) from exc
        return result["prompt_id"]

    def is_queued(self, prompt_id: str) -> bool:
        """该任务是否还在 ComfyUI 的队列里（执行中或排队中）。"""
        queue = self._request("/queue")
        for key in ("queue_running", "queue_pending"):
            for item in queue.get(key) or []:
                # 队列项形如 [priority, prompt_id, prompt, extra_data, outputs]，
                # `in` 是逐元素相等比较、不递归进 dict，故不会有假阳性。
                if isinstance(item, list) and prompt_id in item:
                    return True
                if item == prompt_id:
                    return True
        return False

    def interrupt(self, prompt_id: str | None = None) -> None:
        """best-effort 取消任务；失败只当没发生。

        **一定要带 prompt_id**：ComfyUI 的 /interrupt 不带 id 时是全局中断，会打断
        当时正在跑的任何任务（可能根本不是我们提交的那个）；带 id 时它只中断匹配的
        运行中任务，不匹配就安全跳过。

        调用方通常正在抛别的异常（超时 / 用户中断），取消本身再失败不该把那个更
        重要的异常盖掉。
        """
        payload = {"prompt_id": prompt_id} if prompt_id else {}
        with contextlib.suppress(Exception):
            self._request("/interrupt", payload)

    def wait(self, prompt_id: str, poll_interval: float = 3.0, timeout: float = 7200.0) -> dict:
        """轮询直到该 prompt 执行完毕，返回它的 history 记录。

        用 monotonic 而非 wall clock：deadline 不该被 NTP 回拨影响。
        """
        deadline = monotonic() + timeout
        failures = 0
        missing = 0

        while monotonic() < deadline:
            try:
                history = self._request(f"/history/{prompt_id}")
            except ComfyUnavailable as exc:
                # 单次轮询失败 ≠ 任务失败。此刻任务多半在服务端跑得好好的，
                # 直接退出会让它变成孤儿（prompt_id 只打印过一次，没有重新接管的入口）。
                failures += 1
                if failures >= self.max_poll_failures:
                    raise RuntimeError(
                        f"连续 {failures} 次轮询失败，放弃等待 {prompt_id}；"
                        f"任务可能仍在 ComfyUI 上运行。最后一次错误：{exc}"
                    ) from exc
                sleep(poll_interval)
                continue

            failures = 0
            record = history.get(prompt_id)

            if record:
                missing = 0
                status = record.get("status") or {}
                if status.get("completed"):
                    return record
                if status.get("status_str") == "error":
                    raise RuntimeError(f"执行失败: {json.dumps(status, ensure_ascii=False)[:2000]}")
            elif self._looks_vanished(prompt_id):
                # history 是纯内存态，ComfyUI 被 OOM killer 杀掉后重启即清空，
                # 该 id 永远不会再出现 —— 把这种情况当「还在排队」就是死等到超时。
                missing += 1
                if missing >= _MISSING_GRACE:
                    raise RuntimeError(
                        f"{prompt_id} 既不在历史也不在队列中，"
                        "ComfyUI 可能已重启或队列被清空；该任务不会再有结果。"
                    )
            else:
                missing = 0

            sleep(poll_interval)

        self.interrupt(prompt_id)
        raise TimeoutError(f"等待 {prompt_id} 超时（{timeout}s），已请求服务端中断该任务")

    def _looks_vanished(self, prompt_id: str) -> bool:
        """任务是否已从队列里消失。查不了队列时保守返回 False（当作还在）。"""
        try:
            return not self.is_queued(prompt_id)
        except ComfyUnavailable:
            # 查不到队列只是又一次通信故障，不是任务没了；交给 failures 计数去管。
            return False

    @staticmethod
    def collect_videos(record: dict) -> list[str]:
        """从 history 记录里挑出产出的视频路径（相对 ComfyUI 的 output 目录）。

        SaveVideo 的 filename_prefix 允许带目录（默认 "video/MiniMax_H3"），此时
        history 把结果拆成 subfolder + filename 两个字段，只读 filename 会拼出
        一个不存在的路径。
        """
        found = []
        for node_output in (record.get("outputs") or {}).values():
            for key in ("videos", "images", "gifs"):
                for item in node_output.get(key) or []:
                    if not isinstance(item, dict) or not item.get("filename"):
                        continue
                    subfolder = item.get("subfolder") or ""
                    name = item["filename"]
                    found.append(f"{subfolder}/{name}" if subfolder else name)
        return found
