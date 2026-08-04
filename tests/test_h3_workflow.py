"""H3 工作流参数对齐逻辑的测试。

这些约束不是我们发明的，而是 H3 模型本身的形状要求；填错不会被拒绝，会在采样阶段
炸在张量形状上。故用独立来源交叉验证，而不是拿实现自己的推导当基准。
"""

import pytest

from minimax.h3_workflow import H3TextToVideo, align_length, align_size


class TestAlignLength:
    def test_matches_official_node_default(self):
        """5 秒 @ 24fps 应得 124 —— 与 ComfyUI 节点 MiniMaxH3ImageToVideo 的
        length default=124 吻合。

        该默认值来自 ComfyUI 的节点定义，是独立于本实现推导路径的来源：官方模板用
        表达式算，节点用常量声明，两条路撞上同一个数才说明推导没错。
        """
        assert align_length(5, 24) == 124

    def test_matches_official_template_expression(self):
        """2 秒 @ 24fps 应得 56 —— 官方模板 PrimitiveFloat 默认值 2 的手算结果。

        手算：n = max(5, round(2*24)) = 48；48 % 17 = 14；(5-14) % 17 = 8；48+8 = 56。
        """
        assert align_length(2, 24) == 56

    @pytest.mark.parametrize("seconds", [0, 0.1, 1, 2, 3.5, 5, 10, 15])
    def test_invariant_holds(self, seconds):
        """无论输入什么秒数，结果必须满足 length % 17 == 5。"""
        assert align_length(seconds, 24) % 17 == 5

    def test_never_below_minimum(self):
        """极短输入也不能塌到 0 —— 表达式里的 max(5, ...) 保证下限。"""
        assert align_length(0, 24) >= 5

    def test_monotonic_in_seconds(self):
        """时长变长，帧数不能变少。"""
        lengths = [align_length(s, 24) for s in range(0, 16)]
        assert lengths == sorted(lengths)


class TestAlignSize:
    @pytest.mark.parametrize(
        ("given", "expected"),
        [(864, 864), (870, 864), (1344, 1344), (768, 768), (480, 480), (33, 32), (10, 32)],
    )
    def test_rounds_down_to_multiple_of_32(self, given, expected):
        assert align_size(given) == expected

    @pytest.mark.parametrize("value", [1, 31, 32, 100, 863, 1345])
    def test_always_multiple_of_32(self, value):
        assert align_size(value) % 32 == 0


class TestBuild:
    def test_wires_every_declared_node(self):
        """每个被引用的节点 id 都必须真实存在 —— 防的是接线笔误，
        这类错误 ComfyUI 只会回一个 400，不看响应体根本不知道错在哪。
        """
        workflow = H3TextToVideo(prompt="test").build()
        for node_id, node in workflow.items():
            for value in node["inputs"].values():
                if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                    assert value[0] in workflow, f"节点 {node_id} 引用了不存在的节点 {value[0]}"

    def test_applies_alignment_to_inputs(self):
        """构造时必须把对齐后的值写进节点，而不是原样透传用户输入。"""
        workflow = H3TextToVideo(prompt="test", width=870, height=485, seconds=2).build()
        inputs = workflow["104"]["inputs"]
        assert inputs["width"] == 864
        assert inputs["height"] == 480
        assert inputs["length"] == 56

    def test_audio_and_video_share_one_latent(self):
        """音视频必须解自同一份 latent —— H3 的卖点是音画联合生成，
        接成两份 latent 会得到对不上的音轨。
        """
        workflow = H3TextToVideo(prompt="test").build()
        assert workflow["10"]["inputs"]["samples"] == workflow["23"]["inputs"]["samples"]

    def test_uses_minimax_clip_type(self):
        """CLIPLoader 的 type 必须是 minimax，走 Qwen3-VL 专属分支。"""
        workflow = H3TextToVideo(prompt="test").build()
        assert workflow["13"]["inputs"]["type"] == "minimax"
