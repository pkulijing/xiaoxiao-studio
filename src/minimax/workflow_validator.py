"""校验 ComfyUI UI 格式工作流 json 里那些「填错也不报错」的约束。

三类问题都不会在提交时被 ComfyUI 拦下，而是等到运行中途才炸，或者干脆安静地
产出错误结果：

- 引用了本机没有的权重 —— 加载工作流时节点变红，下拉框回退成别的值；
- CLIPLoader 的 type 与它加载的文本编码器不匹配 —— 走错分支会得到无意义的
  conditioning；每个模型家族有各自的分支名，不是全局同一个值；
- length 不满足 17k+5 —— 采样阶段炸在张量形状上。

UI 格式有两个约定决定了这里的解析方式：`widgets_values` 按「带 widget 的 input」
顺序排列；某个 input 一旦有 link，它的 widget 值就是过期死值，实际值来自上游。

**已知盲区：看不见 subgraph 实例节点上的「提升 widget」。** 官方模板把 loader 收在
subgraph 里，实例节点自带一份 `widgets_values`，它**覆盖**内层同名 widget 且才是生效值；
而这里展平出来的是内层节点，实例节点的 `type` 是个 uuid、进不了任何按节点类型分派的
分支。于是「只在实例层换了编码器、没动内层」这种改法，内层的 clip_name 与 type 仍
自洽（都是旧值），校验会放行，而实际提交给 ComfyUI 的是另一种组合。
要堵住得把实例节点的提升值解析回内层（subgraph 的 `inputs` 顺序 ↔ 实例的
`widgets_values` 顺序），尚未实现。
"""

import json
from dataclasses import dataclass
from pathlib import Path

_WEIGHT_SUFFIX = ".safetensors"

# H3 的帧数必须落在这个模数格点上，官方模板用表达式 n + (5 - n % 17) % 17 对齐。
_LENGTH_MODULUS = 17
_LENGTH_REMAINDER = 5

# CLIPLoader 的 type 取决于它加载的是哪个家族的文本编码器，不是全局定值。
# 键是文件名里的判别子串，值是 ComfyUI 那个 type 枚举里的分支名（见 nodes.py 的
# CLIPLoader.INPUT_TYPES）。**认不出的编码器一律不判** —— 猜一个只会把别人的工作流
# 误报成错的，而这条校验存在的意义正是「填错不报错」，误报会直接毁掉它的可信度。
_CLIP_TYPE_BY_ENCODER = (
    ("qwen3vl_32b_minimax_h3", "minimax"),  # MiniMax H3
    ("qwen_3_4b", "lumina2"),  # Z-Image，在 ComfyUI 里是 Lumina2 的子类
    ("qwen_2.5_vl_7b", "qwen_image"),  # Qwen-Image / Qwen-Image-Edit
)

# 原始模板 json（模板浏览器直出）没有 inputs 数组，widget 名到位置的映射只能靠节点
# 类型的固定顺序。只给真正要校验的节点类型登记，不做通用推断——推断错了会静默读到
# 隔壁 widget 的值，比读不出来更糟。
_WIDGET_ORDER = {
    "CLIPLoader": ("clip_name", "type", "device"),
    "UNETLoader": ("unet_name", "weight_dtype"),
}


def _expected_clip_type(clip_name: object) -> str | None:
    """按文本编码器文件名推出 CLIPLoader.type 应有的值，认不出返回 None。"""
    if not isinstance(clip_name, str):
        return None
    for marker, clip_type in _CLIP_TYPE_BY_ENCODER:
        if marker in clip_name:
            return clip_type
    return None


@dataclass(frozen=True)
class Issue:
    """一条校验发现。`node_type` 用于在图里定位，`message` 面向人。"""

    node_type: str
    message: str


class _Node:
    """UI 格式里的一个节点，负责按 UI 的约定解出 widget 的真实值。"""

    def __init__(self, raw: dict):
        self._raw = raw

    @property
    def type(self) -> str:
        return self._raw.get("type", "<unknown>")

    @property
    def widget_values(self) -> list:
        return self._raw.get("widgets_values") or []

    @property
    def declared_models(self) -> list[str]:
        """`properties.models` 记录的权重来源。

        ComfyUI 据此提示「缺失模型、是否下载」。前端 serialize 不会在改动 widget
        时同步这份元数据，所以它可能与 widget 值指向不同的文件。
        """
        models = (self._raw.get("properties") or {}).get("models") or []
        return [m["name"] for m in models if isinstance(m, dict) and "name" in m]

    def _iter_widgets(self):
        """按 UI 的约定枚举 `(name, value, driven)`。

        `widgets_values` 与「带 widget 的 input」按出现顺序逐一对应，这条对应关系
        是解出真实值的唯一依据，故只在此处实现一次。
        """
        index = 0
        for spec in self._raw.get("inputs") or []:
            if "widget" not in spec:
                continue
            value = self.widget_values[index] if index < len(self.widget_values) else None
            yield spec.get("name"), value, spec.get("link") is not None
            index += 1

    def widget(self, name: str) -> tuple[object, bool]:
        """返回 (值, 是否被上游驱动)。

        找不到该 widget 时返回 (None, False)。被驱动的值不可静态求值，调用方
        应当跳过而不是拿死值当真。

        `inputs` 缺失时按 `_WIDGET_ORDER` 的固定顺序取——原始模板 json 就是这个
        形态。降级条件与 `referenced_weights()` 那处一致：两者若不一致，同一份
        原始模板会在存在性上查得动、在具名 widget 上读成 None 并误报。
        """
        for widget_name, value, driven in self._iter_widgets():
            if widget_name == name:
                return value, driven

        if not self._raw.get("inputs"):
            order = _WIDGET_ORDER.get(self.type, ())
            if name in order:
                index = order.index(name)
                if index < len(self.widget_values):
                    return self.widget_values[index], False

        return None, False

    def referenced_weights(self) -> set[str]:
        """该节点引用的权重文件名，合并 widget 值与 properties.models 两处。

        只认「整个字符串就是一个权重文件名」的 widget 值；说明性节点里那些顺带
        提到文件名的长文本不算引用。

        **被上游驱动的 widget 不算引用**：那是过期死值，实际值来自上游。subgraph
        内层的各种 loader 都是这个形态，据死值查存在性会把完全能跑的工作流误报成
        「权重不存在」。`inputs` 缺失或为空时无从判断 link，退回全量扫——宁可多查。
        """
        if self._raw.get("inputs"):
            from_widgets = {
                value
                for _, value, driven in self._iter_widgets()
                if not driven and isinstance(value, str) and value.endswith(_WEIGHT_SUFFIX)
            }
        else:
            from_widgets = {
                v for v in self.widget_values if isinstance(v, str) and v.endswith(_WEIGHT_SUFFIX)
            }
        return from_widgets | set(self.declared_models)


class WorkflowValidator:
    """按本项目的约束校验工作流，`models_root` 决定权重存在性以谁为准。"""

    def __init__(self, models_root: Path):
        self._models_root = Path(models_root)

    def _available_weights(self) -> set[str]:
        return {p.name for p in self._models_root.rglob("*" + _WEIGHT_SUFFIX)}

    @staticmethod
    def _nodes(workflow: dict) -> list[_Node]:
        """展平顶层节点与所有 subgraph 内部节点。

        H3 与 SeedVR2 的官方模板都把关键节点收在 subgraph 里，不下钻等于没查。
        """
        raw = list(workflow.get("nodes") or [])
        for subgraph in (workflow.get("definitions") or {}).get("subgraphs") or []:
            raw.extend(subgraph.get("nodes") or [])
        return [_Node(n) for n in raw]

    def referenced_weights(self, workflow: dict) -> set[str]:
        return (
            set().union(*(n.referenced_weights() for n in self._nodes(workflow)))
            if workflow.get("nodes") or workflow.get("definitions")
            else set()
        )

    def validate(self, workflow: dict) -> list[Issue]:
        available = self._available_weights()
        issues: list[Issue] = []

        for node in self._nodes(workflow):
            for weight in sorted(node.referenced_weights()):
                if weight not in available:
                    issues.append(Issue(node.type, f"引用了不存在的权重 {weight}"))

            if node.type == "CLIPLoader":
                # clip_name 即便被上游驱动也照用：**推家族与查存在性是两回事**。
                # 查存在性必须跳过被驱动的死值（它可能指向已删除的文件，见
                # referenced_weights 的说明）；而推家族只需知道「这是哪一家的编码器」，
                # 一份模板属于哪个家族不会因为值过期而改变。
                # 反过来若因 clip_name 被驱动就跳过，这条校验对**所有真实工作流**都失效——
                # 官方模板把 loader 收在 subgraph 里，clip_name 一律由输入口驱动。
                clip_name, _ = node.widget("clip_name")
                clip_type, driven = node.widget("type")
                expected = _expected_clip_type(clip_name)
                if expected is not None and not driven and clip_type != expected:
                    issues.append(
                        Issue(
                            node.type,
                            f"type 是 {clip_type!r}，加载 {clip_name} 必须用 {expected!r}",
                        )
                    )

            if node.type in (
                "MiniMaxH3ImageToVideo",
                "MiniMaxH3ReferenceToVideo",
                "EmptyMiniMaxH3LatentAV",
            ):
                length, driven = node.widget("length")
                if (
                    not driven
                    and isinstance(length, int)
                    and length % _LENGTH_MODULUS != _LENGTH_REMAINDER
                ):
                    issues.append(
                        Issue(
                            node.type,
                            f"length={length} 不满足 %{_LENGTH_MODULUS}=={_LENGTH_REMAINDER}，"
                            "会在采样阶段炸张量形状",
                        )
                    )

        return issues

    def validate_file(self, path: Path) -> list[Issue]:
        return self.validate(json.loads(Path(path).read_text(encoding="utf-8")))
