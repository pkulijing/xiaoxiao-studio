"""`solve_size()` 的行为测试。

**它解决的问题**：Qwen-Image-Edit 把参考图按**面积**归一化到 1024²
（`comfy_extras/nodes_qwen.py:92`），生成侧对齐它是个有源码依据的默认；而按面积算
（相对于吸附一张离散分辨率表）能支持任意宽高比——16:9 在 Flux Kontext 那张表里最近的
一档会把宽高比改成 1.851。

所以这个函数要在**保持宽高比**的前提下，把尺寸解到**面积≈1024²**且两边都是 8 的倍数
（VAE 下采样 8×，非整除会对不齐）。

判据：宽高比误差 < 1%、面积落在 1024²±5% 内。宽高比卡得比面积严，是因为宽高比错了
画面会被拉扁（用户直接看得见），而面积在几个百分点内浮动无可见影响。
"""

import math

import pytest

from minimax.portrait_size import solve_size

_UNIT = 1024**2


def _area_ratio(w: int, h: int, target: int = _UNIT) -> float:
    return w * h / target


class Test正常档位:
    def test_竖版_3比4(self):
        """人像默认档。实证中 888×1184 腿部正常。"""
        assert solve_size(3 / 4) == (888, 1184)

    def test_横版_16比9(self):
        """接 I2V 的档。表里最近的 1392×752 会把宽高比改成 1.851，按面积算则保住 16:9。"""
        w, h = solve_size(16 / 9)
        assert (w, h) == (1368, 768)
        assert abs((w / h) / (16 / 9) - 1) < 0.01

    def test_正方形(self):
        assert solve_size(1.0) == (1024, 1024)

    def test_竖版_2比3(self):
        """测试人像 liudehua.jpg 原图 1000×1501 的原生比例。"""
        w, h = solve_size(2 / 3)
        assert abs((w / h) / (2 / 3) - 1) < 0.01
        assert 0.95 <= _area_ratio(w, h) <= 1.05


class Test约束:
    @pytest.mark.parametrize("ar", [0.2, 0.5, 2 / 3, 3 / 4, 1.0, 16 / 9, 2.0, 5.0])
    def test_两边都是8的倍数(self, ar):
        w, h = solve_size(ar)
        assert w % 8 == 0 and h % 8 == 0

    @pytest.mark.parametrize("ar", [0.2, 0.5, 2 / 3, 3 / 4, 1.0, 16 / 9, 2.0, 5.0])
    def test_面积落在正负5个百分点内(self, ar):
        w, h = solve_size(ar)
        assert 0.95 <= _area_ratio(w, h) <= 1.05, f"AR {ar} 解出 {w}x{h}"

    @pytest.mark.parametrize("ar", [0.2, 0.5, 2 / 3, 3 / 4, 1.0, 16 / 9, 2.0, 5.0])
    def test_宽高比误差小于1个百分点(self, ar):
        w, h = solve_size(ar)
        assert abs((w / h) / ar - 1) < 0.01, f"AR {ar} 解出 {w}x{h}（实际 {w / h:.4f}）"

    def test_极端窄长不返回0或负数(self):
        """极端宽高比下 round 到 8 的倍数可能把短边压到 0，那会让 VAEEncode 直接崩。"""
        for ar in (0.01, 100.0):
            w, h = solve_size(ar)
            assert w >= 8 and h >= 8


class Test自定义参数:
    def test_自定义目标面积(self):
        w, h = solve_size(1.0, target_area=512**2)
        assert (w, h) == (512, 512)

    def test_自定义整除粒度(self):
        w, h = solve_size(1.0, multiple=16)
        assert w % 16 == 0 and h % 16 == 0

    def test_小面积配大粒度仍不返回0(self):
        w, h = solve_size(0.1, target_area=64**2, multiple=64)
        assert w >= 64 and h >= 64


class Test非法输入:
    """静默返回垃圾尺寸会一路传到 VAEEncode 才炸，且报错信息与真实病因无关。"""

    @pytest.mark.parametrize("bad", [0, -1, -0.5, math.nan, math.inf, -math.inf])
    def test_非法宽高比抛ValueError(self, bad):
        with pytest.raises(ValueError):
            solve_size(bad)

    @pytest.mark.parametrize("bad", [0, -1])
    def test_非法目标面积抛ValueError(self, bad):
        with pytest.raises(ValueError):
            solve_size(1.0, target_area=bad)

    @pytest.mark.parametrize("bad", [0, -8])
    def test_非法整除粒度抛ValueError(self, bad):
        with pytest.raises(ValueError):
            solve_size(1.0, multiple=bad)
