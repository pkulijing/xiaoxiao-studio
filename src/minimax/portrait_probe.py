"""跑一组人像生成对照实验并汇总结果。

存在的理由是**对照实验容易被静默污染**，两种形态各挡一道：

1. **ComfyUI 的结果缓存**。它按节点输入哈希缓存，参数完全相同的第二次提交直接返回
   上次的结果（实测 1.0 s，而真实计算 55 s），没有任何报错。这里挡两层，因为两层的
   作用域不同：

   - **提交前**按工作流指纹查重，挡住同一个 `PortraitProbe` 实例内的重复，省一次往返；
   - **提交后**检查服务端报的 `execution_cached`，挡住跨进程的情况——ComfyUI 的缓存活在
     **服务端进程**里（`execution.py` 中 `CacheSet` 只在 `PromptExecutor.__init__` 里
     reset），重跑一次同样的命令行就是新进程、空指纹集，只靠第一层完全挡不住。

   第二层的判据是**采样节点在不在 cached 列表里**，而不是「有没有 execution_cached
   事件」：实测第一次真算时该事件同样存在，因为权重加载节点本就命中缓存。
2. **不止一个变量在动**。`area_sweep()` 固定宽高比只扫面积；`speed()` 固定其余一切只换
   步数档。把「只变一样」做进方法里，比每次靠调用方自觉更可靠。
"""

import time
from dataclasses import dataclass, field

from minimax.comfy_client import ComfyClient
from minimax.portrait_edit import PortraitEdit

__all__ = ["SAMPLER_CLASS_TYPES", "PortraitProbe", "ProbeResult", "RepeatedSubmission"]

# 判定「这次到底算没算」看的是采样节点。列成常量而不是内联字面量，是因为它是个硬编码
# 假设：`PortraitEdit` 换用别的采样器而这里没跟上时，匹配集合会静默变空、缓存检测恒不
# 触发——那比没有防护更糟，因为它看起来还在。`run()` 里对「一个都没匹配上」直接报错。
SAMPLER_CLASS_TYPES = frozenset(
    {"KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced"}
)


class RepeatedSubmission(RuntimeError):
    """提交了一份与之前完全相同的工作流——ComfyUI 会直接返回缓存，测不出真实耗时。"""


@dataclass(frozen=True)
class ProbeResult:
    """一次运行的结果。`width` / `height` 是**最终交付**的尺寸，不是生成时的尺寸。"""

    tag: str
    width: int
    height: int
    elapsed: float
    files: list[str]
    cached: bool = False

    def __str__(self) -> str:
        mark = "  [缓存]" if self.cached else ""
        return (
            f"{self.tag:<24} {self.width}x{self.height}  {self.elapsed:6.1f} s  "
            f"{', '.join(self.files)}{mark}"
        )


@dataclass
class PortraitProbe:
    """按同一张输入图跑多组对照实验。

    Attributes:
        image: ComfyUI `input/` 下的人像文件名。
        client: 与 ComfyUI 的交界面；缺省新建一个。
        strict_cache: 命中服务端缓存时是否抛错。对照实验要 `True`（缓存结果等于数据
            作废）；日常出图传 `False`（图还是那张图，撞上缓存只是省了时间），
            结果标 `cached`。
        results: 至今跑过的全部结果，按提交顺序。
    """

    image: str
    client: object = None
    poll_interval: float = 1.0
    strict_cache: bool = True
    results: list[ProbeResult] = field(default_factory=list)
    _seen: set = field(default_factory=set, repr=False)

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = ComfyClient()

    def run(self, tag: str, prompt: str, **kwargs) -> ProbeResult:
        """跑一次并记录。

        Raises:
            RepeatedSubmission: 参数与本实例之前某次完全相同，或（`strict_cache` 为真时）
                服务端报告采样节点命中缓存。
            RuntimeError: 工作流里找不到采样节点——那说明 `SAMPLER_CLASS_TYPES` 与
                `PortraitEdit` 已经对不上，缓存检测其实已经失效。
        """
        spec = PortraitEdit(image=self.image, prompt=prompt, filename_prefix=tag, **kwargs)
        graph = spec.build()

        samplers = {k for k, v in graph.items() if v["class_type"] in SAMPLER_CLASS_TYPES}
        if not samplers:
            raise RuntimeError(
                f"工作流里找不到采样节点（认得的类型：{sorted(SAMPLER_CLASS_TYPES)}）。"
                f"缓存检测依赖它，静默放行会让整层防护形同虚设——请更新 SAMPLER_CLASS_TYPES。"
            )

        # 指纹要排除 SaveImage：它只决定落盘文件名，不参与 KSampler 之前的任何计算，
        # 所以换个 tag 并不能让 ComfyUI 重算——把它算进指纹会让查重形同虚设。
        fingerprint = repr(
            sorted((k, repr(v)) for k, v in graph.items() if v["class_type"] != "SaveImage")
        )
        if fingerprint in self._seen:
            raise RepeatedSubmission(
                f"{tag!r} 与之前某次的参数完全相同，ComfyUI 会返回缓存而非重算。"
                f"换个 seed 或改动某个参数再跑。"
            )

        started = time.time()
        record = self.client.wait(self.client.submit(graph), poll_interval=self.poll_interval)
        elapsed = time.time() - started

        # 指纹在**提交成功之后**才记：提交失败（服务还在加载模型、轮询连续失败、用户中断）
        # 时服务端根本没收到这次请求，若此时已记下指纹，重试会被误判成「之前跑过」，
        # 这组参数就在本实例内永久锁死了。
        self._seen.add(fingerprint)

        # 采样节点命中缓存 = 这次根本没重算，耗时是上一次的。
        cached = bool(samplers & self._cached_nodes(record))
        if cached and self.strict_cache:
            # 注意：抛错时服务端可能已经落盘了一张新文件——SaveImage 的 cache key 含
            # filename_prefix，换个 prefix 重跑会让采样命中缓存、而保存照常执行。
            raise RepeatedSubmission(
                f"{tag!r} 的采样节点命中了 ComfyUI 的服务端缓存，返回的是上一次的结果，"
                f"耗时数据无效（服务端可能仍按新文件名落了一张同样的图）。"
                f"换个 seed 或改动某个参数再跑。"
            )

        width, height = spec.deliver_size or self._generated_size(graph)
        result = ProbeResult(
            tag=tag,
            width=width,
            height=height,
            elapsed=elapsed,
            # 复用 ComfyClient 的收集逻辑：filename_prefix 允许带目录，此时 history 把
            # 结果拆成 subfolder + filename，只取 filename 会拼出不存在的路径。
            # 该方法名带 videos 是历史原因，它同时处理 images / videos / gifs。
            files=ComfyClient.collect_videos(record),
            cached=cached,
        )
        self.results.append(result)
        return result

    def speed(self, prompt: str, **kwargs) -> list[ProbeResult]:
        """Lightning 4 步 vs 40 步，其余一切固定。"""
        return [
            self.run("speed_4step_lightning", prompt=prompt, fast=True, **kwargs),
            self.run("speed_40step", prompt=prompt, fast=False, **kwargs),
        ]

    def area_sweep(
        self,
        prompt: str,
        fractions: tuple[float, ...] = (0.6, 0.7, 0.8, 0.9, 1.0),
        **kwargs,
    ) -> list[ProbeResult]:
        """固定宽高比，只按 1024² 的倍数扫面积。"""
        unit = 1024**2
        return [
            self.run(f"area_{f:.2f}x", prompt=prompt, target_area=int(f * unit), **kwargs)
            for f in fractions
        ]

    @staticmethod
    def _cached_nodes(record: dict) -> set[str]:
        """服务端报的「这些节点直接用了缓存」。"""
        cached: set[str] = set()
        for event, data in (record.get("status") or {}).get("messages") or []:
            if event == "execution_cached":
                cached.update(data.get("nodes") or [])
        return cached

    @staticmethod
    def _generated_size(graph: dict) -> tuple[int, int]:
        resize = graph["resize"]["inputs"]
        return resize["width"], resize["height"]
