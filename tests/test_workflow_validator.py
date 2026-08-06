"""ComfyUI 工作流 json 的静态校验测试。

被校验的三条约束都对应真实踩过的坑，不是假想的：
- 权重引用散落在三处（widget 值、properties.models、说明文字），只查一处会漏；
- CLIPLoader 的 type 填错不会报错，会走错分支；
- length 不满足 17k+5 时 ComfyUI 也不拒绝，会在采样阶段炸张量形状。

fixture 一律手写最小结构，不复用被校验代码的解析假设 —— 否则「解析错了」和
「工作流写错了」会一起绿。
"""

import json

import pytest

from minimax.workflow_validator import WorkflowValidator

# ── 手写的最小 UI 格式工作流骨架 ──────────────────────────────────────
# widgets_values 按「带 widget 的 input」顺序排列，这是 ComfyUI UI 格式的约定。


def _clip_loader(
    clip_name="qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    clip_type="minimax",
    models=None,
    clip_name_link=None,
):
    return {
        "id": 13,
        "type": "CLIPLoader",
        "widgets_values": [clip_name, clip_type, "default"],
        "inputs": [
            {"name": "clip_name", "link": clip_name_link, "widget": {"name": "clip_name"}},
            {"name": "type", "link": None, "widget": {"name": "type"}},
            {"name": "device", "link": None, "widget": {"name": "device"}},
        ],
        "properties": {"models": models if models is not None else [{"name": clip_name}]},
    }


def _minimax_node(length=56, length_link=None):
    return {
        "id": 104,
        "type": "MiniMaxH3ImageToVideo",
        "widgets_values": ["a prompt", 1024, 576, length],
        "inputs": [
            {"name": "clip", "link": 1},
            {"name": "vae", "link": 2},
            {"name": "prompt", "link": None, "widget": {"name": "prompt"}},
            {"name": "width", "link": None, "widget": {"name": "width"}},
            {"name": "height", "link": None, "widget": {"name": "height"}},
            {"name": "length", "link": length_link, "widget": {"name": "length"}},
        ],
        "properties": {},
    }


def _unet_loader(name="minimax_h3_fl2va_pruned_int8_convrot.safetensors"):
    return {
        "id": 6,
        "type": "UNETLoader",
        "widgets_values": [name, "default"],
        "inputs": [
            {"name": "unet_name", "link": None, "widget": {"name": "unet_name"}},
            {"name": "weight_dtype", "link": None, "widget": {"name": "weight_dtype"}},
        ],
        "properties": {"models": [{"name": name}]},
    }


def _workflow(nodes=(), subgraph_nodes=None):
    wf = {"nodes": list(nodes)}
    if subgraph_nodes is not None:
        wf["definitions"] = {
            "subgraphs": [
                {
                    "id": "sg-uuid",
                    "name": "Image to Video (MiniMax H3)",
                    "nodes": list(subgraph_nodes),
                }
            ]
        }
    return wf


@pytest.fixture
def models_root(tmp_path):
    """一个「权重齐备」的假 models 目录，结构与真实布局同构。"""
    for rel in (
        "MiniMax-H3/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "MiniMax-H3/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "MiniMax-H3/vae/minimax_h3_video_vae_fp16.safetensors",
        "MiniMax-H3/vae/minimax_h3_audio_vae_fp32.safetensors",
        "SeedVR2/diffusion_models/seedvr2_3b_int8_convrot.safetensors",
        "SeedVR2/vae/seedvr2_ema_vae_fp16.safetensors",
    ):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")
    return tmp_path


@pytest.fixture
def validator(models_root):
    return WorkflowValidator(models_root)


class TestWeightExistence:
    def test_all_weights_present_passes(self, validator):
        issues = validator.validate(_workflow([_unet_loader(), _clip_loader()]))
        assert issues == []

    def test_missing_weight_is_reported_with_filename(self, validator):
        """删掉非 int8 权重后，仍引用它们的工作流必须被拦下。"""
        issues = validator.validate(
            _workflow([_clip_loader("qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", models=[])])
        )
        assert len(issues) == 1
        assert "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors" in issues[0].message

    def test_missing_weight_in_properties_models_is_reported(self, validator):
        """properties.models 是第二处引用点 —— ComfyUI 据此提示「缺失模型」。

        widget 值已改成 int8、这里仍指向 nvfp4 的组合真实出现过：
        前端 serialize 不会同步这份元数据。
        """
        node = _clip_loader(models=[{"name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"}])
        issues = validator.validate(_workflow([node]))
        assert len(issues) == 1
        assert "nvfp4" in issues[0].message

    def test_driven_weight_widget_is_not_a_reference(self, validator):
        """被上游驱动的权重 widget 是过期死值，不该当成引用去查存在性。

        subgraph 内层的 loader 正是这个形态：clip_name 由外层提升值驱动，内层
        留着模板原值不同步。实测过它无害——把内层值改成一个纯属虚构的文件名，
        graphToPrompt 产出的 API 里仍是外层活值，后端校验返回 200 正常入队。
        据死值报「权重不存在」会把完全能跑的工作流拦下来。
        """
        node = _clip_loader("ghost_encoder.safetensors", models=[], clip_name_link=227)
        assert validator.validate(_workflow([node])) == []

    def test_undriven_weight_widget_is_still_checked(self, validator):
        """没有 link 的才是真正生效的值 —— subgraph 外层的提升 widget 即如此。

        与上一条成对：区分二者的唯一依据就是 link，漏掉这条等于把存在性校验关掉。
        """
        node = _clip_loader("ghost_encoder.safetensors", models=[], clip_name_link=None)
        issues = validator.validate(_workflow([node]))
        assert len(issues) == 1
        assert "ghost_encoder.safetensors" in issues[0].message

    def test_node_without_inputs_array_falls_back_to_full_scan(self, validator):
        """没有 inputs 数组时无从判断 link，只能全量扫——宁可多查不可漏查。"""
        bare = {
            "id": 99,
            "type": "UNETLoader",
            "widgets_values": ["ghost_unet.safetensors", "default"],
            "properties": {},
        }
        issues = validator.validate(_workflow([bare]))
        assert len(issues) == 1
        assert "ghost_unet.safetensors" in issues[0].message

    def test_reaches_into_subgraph(self, validator):
        """H3 模板的关键节点全在 subgraph 里，不下钻等于什么都没查。"""
        issues = validator.validate(
            _workflow(
                nodes=[], subgraph_nodes=[_clip_loader("no_such_encoder.safetensors", models=[])]
            )
        )
        assert len(issues) == 1
        assert "no_such_encoder.safetensors" in issues[0].message


class TestClipType:
    def test_minimax_type_passes(self, validator):
        assert validator.validate(_workflow([_clip_loader()])) == []

    def test_wrong_type_is_reported(self, validator):
        """H3 的文本编码器是 Qwen3-VL，必须走 minimax 专属分支。"""
        issues = validator.validate(_workflow([_clip_loader(clip_type="qwen_image")]))
        assert len(issues) == 1
        assert "minimax" in issues[0].message


class TestLength:
    @pytest.mark.parametrize("length", [5, 22, 56, 124, 362])
    def test_valid_lengths_pass(self, validator, length):
        assert validator.validate(_workflow([_minimax_node(length)])) == []

    @pytest.mark.parametrize("length", [100, 50, 123, 4])
    def test_invalid_length_is_reported(self, validator, length):
        issues = validator.validate(_workflow([_minimax_node(length)]))
        assert len(issues) == 1
        assert "17" in issues[0].message

    def test_driven_length_is_skipped(self, validator):
        """length 被 ComfyMathExpression 驱动时，widgets_values 里是过期的死值。

        官方模板正是这样接的，表达式本身已保证 17k+5。静态求值不了，
        就不能拿死值当真 —— 否则每份官方模板都会误报。
        """
        assert validator.validate(_workflow([_minimax_node(100, length_link=199)])) == []


class TestRealWorkflows:
    """对本仓 configs/workflows/ 下的真实工作流做端到端校验。"""

    WORKFLOWS = ("minimax_h3_t2v.json", "minimax_h3_i2v.json", "seedvr2_upscale_1080p.json")

    # 手工核对过的清单，作为独立于实现的基准
    EXPECTED_WEIGHTS = {
        "minimax_h3_t2v.json": {
            "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
            "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
            "minimax_h3_video_vae_fp16.safetensors",
            "minimax_h3_audio_vae_fp32.safetensors",
        },
        "minimax_h3_i2v.json": {
            "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
            "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
            "minimax_h3_video_vae_fp16.safetensors",
            "minimax_h3_audio_vae_fp32.safetensors",
        },
        "seedvr2_upscale_1080p.json": {
            "seedvr2_3b_int8_convrot.safetensors",
            "seedvr2_ema_vae_fp16.safetensors",
        },
    }

    @pytest.fixture
    def workflows_dir(self):
        from pathlib import Path

        return Path(__file__).resolve().parent.parent / "configs" / "workflows"

    @pytest.mark.parametrize("name", WORKFLOWS)
    def test_referenced_weights_match_expected(self, validator, workflows_dir, name):
        wf = json.loads((workflows_dir / name).read_text(encoding="utf-8"))
        assert validator.referenced_weights(wf) == self.EXPECTED_WEIGHTS[name]

    @pytest.mark.parametrize("name", WORKFLOWS)
    def test_passes_validation(self, validator, workflows_dir, name):
        """权重齐备时三份工作流都应无 issue。

        models_root 是造出来的假目录而非真实 models/，所以这条在任何机器上
        都跑得动，也不会因为本机少下了某个权重而变红。
        """
        wf = json.loads((workflows_dir / name).read_text(encoding="utf-8"))
        assert validator.validate(wf) == []

    @pytest.mark.parametrize("name", WORKFLOWS)
    def test_no_non_int8_weights(self, workflows_dir, name):
        """本机已定档 int8，工作流里不许再出现 nvfp4 / fp8 引用。"""
        raw = (workflows_dir / name).read_text(encoding="utf-8")
        assert "nvfp4" not in raw
        assert "fp8_scaled" not in raw
