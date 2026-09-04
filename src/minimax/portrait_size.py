"""按面积求解生成尺寸。

**为什么不是「从一张偏好分辨率表里挑最近的一档」**：Qwen-Image-Edit 把参考图按
**面积**归一化到 1024²、保持原宽高比，不吸附任何离散档：

    total = int(1024 * 1024)                                    # nodes_qwen.py:92
    scale_by = math.sqrt(total / (samples.shape[3] * samples.shape[2]))
    width  = round(samples.shape[3] * scale_by / 8.0) * 8

而 KSampler 的 latent 面积由工作流里 `VAEEncode` 的输入尺寸决定。让生成侧与模型归一化
参考图用的面积一致，是个有源码依据的默认。

**它不是用来修人体比例失真的**：那条因果验过，不成立——0.75×1024² 与 1.00×1024² 两档
各跑 20 个相同 seed 合计 40 张，畸变数均为 0；失真的自变量是 prompt 内容（腿部轮廓被
衣物遮挡 + 大步幅动作），压制手段见 `portrait_edit.DEFAULT_PROPORTION_GUARD`。

按面积算真正换来的是**支持任意宽高比**。`comfy_extras/nodes_flux.py` 的
`PREFERRED_KONTEXT_RESOLUTIONS` 那 17 档面积**恰好都≈1024²**，是面积约束在若干宽高比上
的采样；吸附它只能得到表里那些比例，而 16:9 在表里最近的一档是 1392×752，宽高比被改成
1.851。按面积算得 1368×768，16:9 基本保住。
"""

import math

__all__ = ["solve_size"]


def solve_size(
    aspect_ratio: float,
    target_area: int = 1024**2,
    multiple: int = 8,
) -> tuple[int, int]:
    """在保持宽高比的前提下，解出面积≈`target_area` 且两边均为 `multiple` 倍数的尺寸。

    Args:
        aspect_ratio: 目标宽高比（宽 / 高），须为正有限数。
        target_area: 目标面积，默认 1024²，即 Qwen-Image-Edit 归一化参考图用的面积。
        multiple: 两边的整除粒度，默认 8（VAE 下采样 8×，非整除会对不齐）。

    Returns:
        `(width, height)`，均为 `multiple` 的正整数倍。

    Raises:
        ValueError: 宽高比非正或非有限、目标面积非正、整除粒度非正。
    """
    if not math.isfinite(aspect_ratio) or aspect_ratio <= 0:
        raise ValueError(f"宽高比须为正有限数，收到 {aspect_ratio!r}")
    if target_area <= 0:
        raise ValueError(f"目标面积须为正数，收到 {target_area!r}")
    if multiple <= 0:
        raise ValueError(f"整除粒度须为正数，收到 {multiple!r}")

    # 由 w * h = target_area 与 w / h = aspect_ratio 解出 w，再据 w 反解 h。
    # 先定 w 再反解 h（而不是两边各自独立取整）是为了让宽高比的误差只来自一次取整——
    # 两边独立取整会让误差叠加，极端比例下能把宽高比顶出 1% 之外。
    width = _round_to(math.sqrt(target_area * aspect_ratio), multiple)
    height = _round_to(width / aspect_ratio, multiple)
    return width, height


def _round_to(value: float, multiple: int) -> int:
    """四舍五入到 `multiple` 的倍数，下限是一个 `multiple`。

    下限不能省：极端宽高比（或很小的 `target_area` 配很大的 `multiple`）会把短边算到
    半个 `multiple` 以内，取整后成 0，一路传到 `VAEEncode` 才炸，且报错与真实病因无关。
    """
    return max(round(value / multiple) * multiple, multiple)
