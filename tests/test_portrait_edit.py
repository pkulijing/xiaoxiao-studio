"""`PortraitEdit.build()` 的装配测试。

只验证「构造出来的图对不对」，不起 ComfyUI —— 抓的是接错线、参数填错档、
画幅算错这类装配错误。真实跑通由 `scripts/probe_portrait.py` 负责。
"""

import pytest

from minimax.portrait_edit import (
    DEFAULT_PROPORTION_GUARD,
    I2V_DELIVER_SIZE,
    LANDSCAPE_16_9,
    PORTRAIT_3_4,
    PortraitEdit,
)


def _nodes_of(graph: dict, class_type: str) -> list[dict]:
    return [n for n in graph.values() if n["class_type"] == class_type]


def _only(graph: dict, class_type: str) -> dict:
    got = _nodes_of(graph, class_type)
    assert len(got) == 1, f"期望恰好一个 {class_type}，实际 {len(got)} 个"
    return got[0]


@pytest.fixture
def fast() -> dict:
    return PortraitEdit(image="p.jpg", prompt="做某事").build()


@pytest.fixture
def slow() -> dict:
    return PortraitEdit(image="p.jpg", prompt="做某事", fast=False).build()


class Test基本装配:
    def test_必要节点齐全(self, fast):
        for ct in (
            "UNETLoader",
            "CLIPLoader",
            "VAELoader",
            "LoadImage",
            "ModelSamplingAuraFlow",
            "CFGNorm",
            "VAEEncode",
            "KSampler",
            "VAEDecode",
            "SaveImage",
        ):
            assert _nodes_of(fast, ct), f"缺少 {ct}"

    def test_两个文本编码器分别接正负(self, fast):
        encoders = _nodes_of(fast, "TextEncodeQwenImageEditPlus")
        assert len(encoders) == 2
        prompts = sorted(e["inputs"]["prompt"] for e in encoders)
        assert prompts[0] == ""  # 负向
        assert prompts[1].startswith("做某事")  # 正向，尾部还有比例约束词

    def test_参考图同时喂给两个文本编码器和VAEEncode(self, fast):
        """漏接任一个都不报错，只是悄悄退化：文本编码器少了图就变成纯文生图。"""
        scale = [k for k, n in fast.items() if n["class_type"] == "ImageScale"][0]
        for e in _nodes_of(fast, "TextEncodeQwenImageEditPlus"):
            assert e["inputs"]["image1"] == [scale, 0]
        assert _only(fast, "VAEEncode")["inputs"]["pixels"] == [scale, 0]

    def test_KSampler接的是经过采样调整的模型而非裸UNET(self, fast):
        """ModelSamplingAuraFlow(shift 3.1) 与 CFGNorm 照抄官方模板，跳过会改变出图。"""
        ks = _only(fast, "KSampler")
        cfgnorm_id = [k for k, n in fast.items() if n["class_type"] == "CFGNorm"][0]
        assert ks["inputs"]["model"] == [cfgnorm_id, 0]


class Test快慢两档:
    def test_快档挂Lightning_LoRA并用4步(self, fast):
        assert _nodes_of(fast, "LoraLoaderModelOnly")
        ks = _only(fast, "KSampler")
        assert ks["inputs"]["steps"] == 4
        assert ks["inputs"]["cfg"] == 1.0

    def test_慢档不挂LoRA并用40步(self, slow):
        assert not _nodes_of(slow, "LoraLoaderModelOnly")
        ks = _only(slow, "KSampler")
        assert ks["inputs"]["steps"] == 40
        assert ks["inputs"]["cfg"] == 3.0

    def test_LoRA插在UNET与采样调整之间(self, fast):
        """插错位置（如挂到 CFGNorm 之后）不报错，但 4 步会糊成一团。"""
        lora_id = [k for k, n in fast.items() if n["class_type"] == "LoraLoaderModelOnly"][0]
        unet_id = [k for k, n in fast.items() if n["class_type"] == "UNETLoader"][0]
        assert fast[lora_id]["inputs"]["model"] == [unet_id, 0]
        assert _only(fast, "ModelSamplingAuraFlow")["inputs"]["model"] == [lora_id, 0]


class Test画幅:
    def test_竖版按面积解到888x1184(self, fast):
        scale = _only(fast, "ImageScale")
        assert (scale["inputs"]["width"], scale["inputs"]["height"]) == (888, 1184)

    def test_横版生成1368x768而非直接1024x576(self):
        """实测直接按 1024×576 生成时模型倾向远景构图，人物小、细节少。"""
        g = PortraitEdit(image="p.jpg", prompt="x", aspect_ratio=LANDSCAPE_16_9).build()
        gen = [
            n
            for n in _nodes_of(g, "ImageScale")
            if n["inputs"]["image"][0]
            == [k for k, n2 in g.items() if n2["class_type"] == "LoadImage"][0]
        ][0]
        assert (gen["inputs"]["width"], gen["inputs"]["height"]) == (1368, 768)

    def test_不指定交付尺寸时只有一个缩放节点(self, fast):
        assert len(_nodes_of(fast, "ImageScale")) == 1

    def test_指定交付尺寸时出图后再缩一次(self):
        g = PortraitEdit(
            image="p.jpg", prompt="x", aspect_ratio=LANDSCAPE_16_9, deliver_size=I2V_DELIVER_SIZE
        ).build()
        scales = _nodes_of(g, "ImageScale")
        assert len(scales) == 2
        decode_id = [k for k, n in g.items() if n["class_type"] == "VAEDecode"][0]
        after = [s for s in scales if s["inputs"]["image"] == [decode_id, 0]]
        assert len(after) == 1
        assert (after[0]["inputs"]["width"], after[0]["inputs"]["height"]) == (1024, 576)

    def test_交付缩放接在保存之前(self):
        """接反了会保存未缩放的图，而 I2V 那边只认 1024×576。"""
        g = PortraitEdit(
            image="p.jpg", prompt="x", aspect_ratio=LANDSCAPE_16_9, deliver_size=I2V_DELIVER_SIZE
        ).build()
        decode_id = [k for k, n in g.items() if n["class_type"] == "VAEDecode"][0]
        deliver_id = [
            k
            for k, n in g.items()
            if n["class_type"] == "ImageScale" and n["inputs"]["image"] == [decode_id, 0]
        ][0]
        assert _only(g, "SaveImage")["inputs"]["images"] == [deliver_id, 0]


class Test比例约束词:
    """实测：长大衣 + 走路这类「腿部轮廓被遮挡 + 大步幅」的 prompt，20 张里约 10 张
    腿部比例失调；同 prompt 尾部追加比例约束词后降到 0–1 张。"""

    def test_默认追加到正向prompt(self):
        g = PortraitEdit(image="p.jpg", prompt="走在街上").build()
        pos = [
            n
            for n in g.values()
            if n["class_type"] == "TextEncodeQwenImageEditPlus"
            and n["inputs"]["prompt"].startswith("走在街上")
        ][0]
        assert pos["inputs"]["prompt"].endswith(DEFAULT_PROPORTION_GUARD)
        assert pos["inputs"]["prompt"].startswith("走在街上")

    def test_不追加到负向prompt(self):
        """cfg=1.0 时负向分支本就不起作用，往里塞约束词只会造成误导。"""
        g = PortraitEdit(image="p.jpg", prompt="走在街上").build()
        neg = [
            n
            for n in g.values()
            if n["class_type"] == "TextEncodeQwenImageEditPlus"
            and not n["inputs"]["prompt"].startswith("走在街上")
        ][0]
        assert neg["inputs"]["prompt"] == ""

    def test_传None即关闭(self):
        """要大动作幅度的场景得能关掉——约束词的代价是构图趋于保守。"""
        g = PortraitEdit(image="p.jpg", prompt="走在街上", proportion_guard=None).build()
        prompts = [
            n["inputs"]["prompt"]
            for n in g.values()
            if n["class_type"] == "TextEncodeQwenImageEditPlus"
        ]
        assert "走在街上" in prompts

    def test_可换成场景专用的约束词(self):
        g = PortraitEdit(image="p.jpg", prompt="跑步", proportion_guard="Custom guard.").build()
        pos = [
            n["inputs"]["prompt"]
            for n in g.values()
            if n["class_type"] == "TextEncodeQwenImageEditPlus"
            and n["inputs"]["prompt"].startswith("跑步")
        ][0]
        assert pos == "跑步 Custom guard."

    def test_空prompt加了约束词仍被拒(self):
        """约束词不能让一个空指令变得合法。"""
        with pytest.raises(ValueError):
            PortraitEdit(image="p.jpg", prompt="  ").build()


class Test目标面积:
    """面积维度要能做对照实验，故它必须可调。"""

    def test_默认面积是1024的平方(self):
        g = PortraitEdit(image="p.jpg", prompt="x").build()
        scale = _only(g, "ImageScale")
        area = scale["inputs"]["width"] * scale["inputs"]["height"]
        assert 0.95 <= area / 1024**2 <= 1.05

    def test_目标面积透传给尺寸求解(self):
        g = PortraitEdit(image="p.jpg", prompt="x", aspect_ratio=1.0, target_area=512**2).build()
        scale = _only(g, "ImageScale")
        assert (scale["inputs"]["width"], scale["inputs"]["height"]) == (512, 512)

    def test_解出0点75倍面积的档位(self):
        """0.75×1024² 在 3:4 下正好是 768×1024，是面积对照实验用过的一档。"""
        g = PortraitEdit(
            image="p.jpg", prompt="x", aspect_ratio=3 / 4, target_area=int(0.75 * 1024**2)
        ).build()
        scale = _only(g, "ImageScale")
        assert (scale["inputs"]["width"], scale["inputs"]["height"]) == (768, 1024)


class Test参数透传:
    def test_seed与文件名前缀透传(self):
        g = PortraitEdit(image="p.jpg", prompt="x", seed=999, filename_prefix="abc").build()
        assert _only(g, "KSampler")["inputs"]["seed"] == 999
        assert _only(g, "SaveImage")["inputs"]["filename_prefix"] == "abc"

    def test_默认宽高比是竖版3比4(self):
        assert PortraitEdit(image="p.jpg", prompt="x").aspect_ratio == PORTRAIT_3_4


class Test非法输入:
    @pytest.mark.parametrize("bad", ["", "   "])
    def test_空prompt被拒(self, bad):
        """空 prompt 会让模型原样重绘输入图，白跑一次且没有报错。"""
        with pytest.raises(ValueError):
            PortraitEdit(image="p.jpg", prompt=bad).build()

    def test_空图片名被拒(self):
        with pytest.raises(ValueError):
            PortraitEdit(image="", prompt="x").build()
