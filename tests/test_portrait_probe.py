"""`PortraitProbe` 的装配与防护测试。

`_StubClient` 把与 ComfyUI 的交界面换成预置报文，其余装配走真实代码
（同 `test_smoke.py` 的做法）。
"""

import pytest

from minimax.portrait_probe import SAMPLER_CLASS_TYPES, PortraitProbe, RepeatedSubmission

_RECORD = {
    "status": {"completed": True, "messages": []},
    "outputs": {
        "save": {"images": [{"filename": "x_00001_.png", "subfolder": "", "type": "output"}]}
    },
}


def _cached_record(nodes: list[str]) -> dict:
    """ComfyUI 命中缓存时在 status.messages 里报的 execution_cached 事件。"""
    return {
        "status": {"completed": True, "messages": [["execution_cached", {"nodes": nodes}]]},
        "outputs": _RECORD["outputs"],
    }


class _StubClient:
    """记下提交过的工作流，返回预置报文。"""

    def __init__(self, record: dict | None = None):
        self.submitted: list[dict] = []
        self.record = record or _RECORD

    def submit(self, workflow: dict) -> str:
        self.submitted.append(workflow)
        return f"pid-{len(self.submitted)}"

    def wait(self, prompt_id: str, poll_interval: float = 3.0, timeout: float = 7200.0) -> dict:
        return self.record


@pytest.fixture
def stub() -> _StubClient:
    return _StubClient()


@pytest.fixture
def probe(stub) -> PortraitProbe:
    return PortraitProbe(image="p.jpg", client=stub)


class Test单次运行:
    def test_返回生成尺寸与产物(self, probe):
        r = probe.run("t", prompt="做某事")
        assert r.tag == "t"
        assert (r.width, r.height) == (888, 1184)
        assert r.files == ["x_00001_.png"]
        assert r.elapsed >= 0

    def test_交付尺寸覆盖报告里的尺寸(self, probe):
        """报告要说的是「最终交付多大」，不是「生成时多大」。"""
        r = probe.run("t", prompt="x", aspect_ratio=16 / 9, deliver_size=(1024, 576))
        assert (r.width, r.height) == (1024, 576)


class Test防缓存命中:
    """ComfyUI 按节点输入哈希缓存：参数完全相同的第二次提交直接返回上次结果（实测
    1.0 s）。量速度时撞上它会得到一个「快得不真实」的数字，且没有任何报错。"""

    def test_重复提交同参数被拒(self, probe):
        probe.run("a", prompt="同一个")
        with pytest.raises(RepeatedSubmission):
            probe.run("b", prompt="同一个")

    def test_只有tag不同不算不同(self, probe):
        """tag 只进 filename_prefix，不影响 KSampler 之前的任何节点，挡不住缓存。"""
        probe.run("a", prompt="x")
        with pytest.raises(RepeatedSubmission):
            probe.run("different-tag", prompt="x")

    def test_换seed即可(self, probe):
        probe.run("a", prompt="x", seed=1)
        probe.run("b", prompt="x", seed=2)
        assert len(probe.results) == 2

    def test_换步数档即可(self, probe):
        probe.run("a", prompt="x", fast=True)
        probe.run("b", prompt="x", fast=False)
        assert len(probe.results) == 2


class Test跨进程缓存检测:
    """进程内的 `_seen` 只挡得住同一个 `PortraitProbe` 实例内的重复提交。而 ComfyUI 的
    缓存活在**服务端进程**里（`execution.py` 中 `CacheSet` 只在 `PromptExecutor.__init__`
    里 reset），跨 prompt 常驻——重跑一次同样的命令行就是新进程、空 `_seen`，提交照样
    放行，服务端直接返回缓存。故还需提交后的兜底判定。

    判据是**采样节点在不在 cached 列表里**，不是「有没有 execution_cached 事件」：
    实测第一次真算时该事件同样存在（loader 节点本就命中缓存）。
    """

    def test_采样节点命中缓存时抛错(self):
        stub = _StubClient(_cached_record(["unet", "clip", "sample", "decode", "save"]))
        probe = PortraitProbe(image="p.jpg", client=stub)
        with pytest.raises(RepeatedSubmission):
            probe.run("t", prompt="x")

    def test_只有加载节点命中缓存时放行(self):
        """权重加载节点几乎总是命中缓存，那是正常的，不代表结果是旧的。"""
        stub = _StubClient(_cached_record(["unet", "clip", "vae"]))
        probe = PortraitProbe(image="p.jpg", client=stub)
        assert probe.run("t", prompt="x").files


class Test产物路径:
    def test_保留subfolder(self):
        """`--prefix` 允许带目录（如 renders/portrait），此时 ComfyUI 把结果拆成
        subfolder + filename，只取 filename 会拼出一个不存在的路径。"""
        stub = _StubClient(
            {
                "status": {"completed": True, "messages": []},
                "outputs": {
                    "save": {
                        "images": [
                            {"filename": "a_00001_.png", "subfolder": "renders", "type": "output"}
                        ]
                    }
                },
            }
        )
        probe = PortraitProbe(image="p.jpg", client=stub)
        assert probe.run("renders/a", prompt="x").files == ["renders/a_00001_.png"]


class Test提交失败后可重试:
    """指纹若在提交**之前**写入且不回滚，一次失败的提交会把这组参数在本实例内永久
    锁死：重试时被当成「之前跑过」，而服务端其实从未收到过它，也没有任何缓存。"""

    def test_提交抛异常后同参数可重试(self):
        class _FlakyClient(_StubClient):
            def __init__(self):
                super().__init__()
                self.calls = 0

            def submit(self, workflow):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("服务还在加载模型")
                return super().submit(workflow)

        probe = PortraitProbe(image="p.jpg", client=_FlakyClient())
        with pytest.raises(RuntimeError):
            probe.run("t", prompt="x")
        # 第二次不该被误判为重复提交
        assert probe.run("t", prompt="x").files


class Test宽松缓存模式:
    """日常出图与对照实验对缓存的态度不同：前者撞上缓存无所谓（图还是那张图），
    后者撞上就等于数据作废。默认严格，日常 CLI 传 strict_cache=False。"""

    def test_宽松模式下命中缓存不抛错并标记(self):
        stub = _StubClient(_cached_record(["sample", "decode"]))
        probe = PortraitProbe(image="p.jpg", client=stub, strict_cache=False)
        r = probe.run("t", prompt="x")
        assert r.cached is True
        assert r.files

    def test_严格模式下仍抛错(self):
        stub = _StubClient(_cached_record(["sample", "decode"]))
        probe = PortraitProbe(image="p.jpg", client=stub, strict_cache=True)
        with pytest.raises(RepeatedSubmission):
            probe.run("t", prompt="x")

    def test_没命中缓存时cached为假(self, probe):
        assert probe.run("t", prompt="x").cached is False


class Test采样节点识别:
    """`class_type` 是硬编码假设。若 `PortraitEdit` 改用别的采样器而这里没跟上，
    `samplers` 会静默变空、整层缓存检测恒不触发——那比没有防护更糟，因为它看起来还在。"""

    def test_常量覆盖当前使用的采样器(self):
        assert "KSampler" in SAMPLER_CLASS_TYPES

    def test_找不到采样节点时报错而非静默放行(self, probe, monkeypatch):
        monkeypatch.setattr("minimax.portrait_probe.SAMPLER_CLASS_TYPES", frozenset())
        with pytest.raises(RuntimeError, match="采样节点"):
            probe.run("t", prompt="x")


class Test速度对照:
    def test_产出快慢两条且除步数外一致(self, probe, stub):
        rs = probe.speed(prompt="x")
        assert len(rs) == 2
        fast, slow = stub.submitted
        assert fast["sample"]["inputs"]["steps"] == 4
        assert slow["sample"]["inputs"]["steps"] == 40
        assert fast["resize"]["inputs"] == slow["resize"]["inputs"]
        assert fast["positive"]["inputs"]["prompt"] == slow["positive"]["inputs"]["prompt"]


class Test面积扫描:
    def test_按倍数扫出对应尺寸(self, probe, stub):
        rs = probe.area_sweep(prompt="x", fractions=(0.75, 1.0))
        assert [(r.width, r.height) for r in rs] == [(768, 1024), (888, 1184)]

    def test_扫描各档宽高比保持一致(self, probe):
        """扫描要的是「只有面积在变」，宽高比跟着漂就不是对照实验了。"""
        rs = probe.area_sweep(prompt="x", fractions=(0.6, 0.8, 1.0))
        ratios = [r.width / r.height for r in rs]
        assert max(ratios) - min(ratios) < 0.01
