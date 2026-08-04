"""端到端 smoke：编排器 `ComfyClient` 的 happy-path integration test。

抓的是装配错误（missing import / 参数顺序对换 / self.X 未初始化），不抓业务正确性。
详见 playbooks/python.md §3.7 与 §4。

`_request` 是与 ComfyUI 的唯一交界面，打桩它即可在不起服务的前提下跑完整条
「构造工作流 → 提交 → 轮询 → 收集产物」链路。桩返回的报文是真实跑过一次 H3 后
从 `/prompt` 与 `/history` 取回的结构。
"""

import pytest

from minimax.comfy_client import ComfyClient
from minimax.h3_workflow import H3TextToVideo

_PROMPT_ID = "fd3aaae8-63d0-44bb-b1f3-2044fbc71c24"

_DONE_RECORD = {
    "status": {"completed": True, "status_str": "success"},
    "outputs": {
        "92": {
            "images": [
                {"filename": "MiniMax_H3_00001_.mp4", "subfolder": "video", "type": "output"}
            ],
            "animated": [True],
        }
    },
}


class _StubClient(ComfyClient):
    """把与 ComfyUI 的唯一交界面 `_request` 换成预置报文，其余装配全部走真实代码。"""

    def __init__(self, responses):
        super().__init__()
        self._responses = list(responses)
        self.calls: list[tuple[str, dict | None]] = []

    def _request(self, path: str, payload: dict | None = None) -> dict:
        self.calls.append((path, payload))
        return self._responses.pop(0)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """轮询里的 sleep 在测试中一律跳过，否则每个用例都要真等一个 poll_interval。

    目标是被测模块自己的名字绑定，不是 stdlib `time` 模块的属性 —— 写成
    `minimax.comfy_client.time.sleep` 会改到全进程的 time 模块上去。
    """
    monkeypatch.setattr("minimax.comfy_client.sleep", lambda _: None)


def test_happy_path_build_submit_wait_collect():
    """完整链路跑通不报错，且产出路径正确 —— 本文件的核心用途。"""
    client = _StubClient([{"prompt_id": _PROMPT_ID}, {_PROMPT_ID: _DONE_RECORD}])
    workflow = H3TextToVideo(prompt="a cat playing piano").build()

    prompt_id = client.submit(workflow)
    record = client.wait(prompt_id, poll_interval=0)
    videos = client.collect_videos(record)

    assert prompt_id == _PROMPT_ID
    assert videos == ["video/MiniMax_H3_00001_.mp4"]


def test_submit_posts_workflow_under_prompt_key():
    """ComfyUI 的 /prompt 要的是 {"prompt": <workflow>} 而非裸 workflow。

    包错一层不会被类型系统拦住，只会在真实提交时回一个 400。
    """
    client = _StubClient([{"prompt_id": _PROMPT_ID}])
    workflow = H3TextToVideo(prompt="test").build()
    client.submit(workflow)

    path, payload = client.calls[0]
    assert path == "/prompt"
    assert payload == {"prompt": workflow}


def test_wait_polls_history_of_that_prompt():
    """轮询路径必须带上 prompt_id，否则拿到的是全量历史。"""
    client = _StubClient([{_PROMPT_ID: _DONE_RECORD}])
    client.wait(_PROMPT_ID, poll_interval=0)

    assert client.calls[0][0] == f"/history/{_PROMPT_ID}"


def test_wait_keeps_polling_until_completed():
    """记录尚未出现、或出现但未完成时，必须继续轮询而不是当作完成返回。"""
    client = _StubClient(
        [
            {},  # 任务刚提交，history 里还没有这条
            {_PROMPT_ID: {"status": {"completed": False}}},  # 执行中
            {_PROMPT_ID: _DONE_RECORD},
        ]
    )
    record = client.wait(_PROMPT_ID, poll_interval=0)

    assert len(client.calls) == 3
    assert record is _DONE_RECORD


def test_wait_raises_on_execution_error():
    """ComfyUI 报错时必须抛出，不能静默返回一个没有 outputs 的记录。"""
    client = _StubClient([{_PROMPT_ID: {"status": {"status_str": "error", "messages": ["boom"]}}}])

    with pytest.raises(RuntimeError, match="执行失败"):
        client.wait(_PROMPT_ID, poll_interval=0)


def test_wait_times_out_instead_of_hanging():
    """超时必须抛 TimeoutError —— 否则后台任务会无声地挂死。"""
    client = _StubClient([{} for _ in range(50)])

    with pytest.raises(TimeoutError):
        client.wait(_PROMPT_ID, poll_interval=0, timeout=-1)
