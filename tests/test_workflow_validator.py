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


def _bare_clip_loader(clip_name, clip_type):
    """未经 UI serialize 的原始模板形态：只有 widgets_values，没有 inputs 数组。

    模板浏览器直出的 json 就是这个样子。此时 widget 名到位置的映射只能靠节点
    类型的固定顺序，靠不了 inputs。
    """
    return {
        "id": 77,
        "type": "CLIPLoader",
        "widgets_values": [clip_name, clip_type, "default"],
        "properties": {},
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
        "MiniMax-H3/diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors",
        "MiniMax-H3/text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "MiniMax-H3/vae/minimax_h3_video_vae_fp16.safetensors",
        "MiniMax-H3/vae/minimax_h3_audio_vae_fp32.safetensors",
        "Z-Image/diffusion_models/z_image_turbo_int8_convrot.safetensors",
        "Z-Image/text_encoders/qwen_3_4b_fp8_mixed.safetensors",
        "Z-Image/vae/ae.safetensors",
        "Qwen-Image-Edit/diffusion_models/qwen_image_edit_2511_int8_convrot.safetensors",
        "Qwen-Image-Edit/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors",
        "Qwen-Image-Edit/vae/qwen_image_vae.safetensors",
        "Qwen-Image-Edit/loras/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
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


class TestClipTypeAcrossFamilies:
    """CLIPLoader 的 type 该是什么，取决于它加载的是哪个家族的文本编码器。

    这条校验一度写死 minimax——对 H3 是对的，对别的模型全是误报。三个家族的取值
    都取自官方模板实测：H3 的 qwen3vl_32b
    走 minimax，Z-Image 的 qwen_3_4b 走 lumina2（Z-Image 在 ComfyUI 里是 Lumina2
    的子类，见 comfy/supported_models.py 的 `class ZImage(Lumina2)`），
    Qwen-Image-Edit 的 qwen_2.5_vl_7b 走 qwen_image。
    """

    def test_z_image_lumina2_passes(self, validator):
        node = _clip_loader("qwen_3_4b_fp8_mixed.safetensors", "lumina2")
        assert validator.validate(_workflow([node])) == []

    def test_z_image_wrong_type_is_reported(self, validator):
        node = _clip_loader("qwen_3_4b_fp8_mixed.safetensors", "minimax")
        issues = validator.validate(_workflow([node]))
        assert len(issues) == 1
        assert "lumina2" in issues[0].message

    def test_qwen_image_edit_passes(self, validator):
        node = _clip_loader("qwen_2.5_vl_7b_fp8_scaled.safetensors", "qwen_image")
        assert validator.validate(_workflow([node])) == []

    def test_qwen_image_edit_wrong_type_is_reported(self, validator):
        node = _clip_loader("qwen_2.5_vl_7b_fp8_scaled.safetensors", "lumina2")
        issues = validator.validate(_workflow([node]))
        assert len(issues) == 1
        assert "qwen_image" in issues[0].message

    def test_mixed_family_graph_passes(self, validator):
        """串链工作流里会同时出现多个家族的 CLIPLoader，逐节点判定才不会打架。"""
        wf = _workflow(
            [
                _clip_loader(),
                _clip_loader("qwen_3_4b_fp8_mixed.safetensors", "lumina2"),
                _clip_loader("qwen_2.5_vl_7b_fp8_scaled.safetensors", "qwen_image"),
            ]
        )
        assert validator.validate(wf) == []

    def test_driven_clip_name_still_checks_type(self, validator):
        """clip_name 被上游驱动时**照样**要校验 type —— 真实工作流全长这样。

        官方模板把 loader 收在 subgraph 里，clip_name 由 subgraph 的输入口驱动，而 type
        是内层节点自己的值。若因为 clip_name 被驱动就跳过 type 校验，这条校验对**所有**
        真实文件都失效，只在手写 fixture 上绿。
        """
        node = _clip_loader("qwen_3_4b_fp8_mixed.safetensors", "minimax", clip_name_link=74)
        issues = validator.validate(_workflow([node]))
        assert len(issues) == 1
        assert "lumina2" in issues[0].message

    def test_driven_clip_name_with_correct_type_passes(self, validator):
        node = _clip_loader("qwen_3_4b_fp8_mixed.safetensors", "lumina2", clip_name_link=74)
        assert validator.validate(_workflow([node])) == []

    def test_unknown_encoder_is_not_guessed(self, validator):
        """认不出的文本编码器就不判 type——猜一个只会制造误报。

        这里特意用一个真实存在于 fixture 的权重名，免得断言被「权重不存在」
        那条 issue 顶掉，从而测不到本条想测的东西。
        """
        node = _clip_loader("minimax_h3_video_vae_fp16.safetensors", "stable_diffusion")
        assert validator.validate(_workflow([node])) == []


class TestWidgetWithoutInputsArray:
    """原始模板 json 没有 inputs 数组，widget 值只能按节点类型的固定顺序取。

    referenced_weights() 早有降级全扫，widget() 却没有，于是同一份原始模板在存在性
    上查得动、在 type 上却读成 None 并误报。两者必须一致——从模板浏览器直接导入的
    工作流就是这个形态，必然撞上。
    """

    def test_correct_type_without_inputs_passes(self, validator):
        node = _bare_clip_loader("qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "minimax")
        assert validator.validate(_workflow([node])) == []

    def test_wrong_type_without_inputs_is_reported(self, validator):
        node = _bare_clip_loader("qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "qwen_image")
        issues = validator.validate(_workflow([node]))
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

    WORKFLOWS = (
        "minimax_h3_t2v.json",
        "minimax_h3_i2v.json",
        "minimax_h3_r2v.json",
        "seedvr2_upscale_1080p.json",
        "z_image_t2i.json",
        "qwen_image_edit_i2i.json",
        "qwen_image_edit_multiref.json",
    )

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
        "minimax_h3_r2v.json": {
            "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
            "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
            "minimax_h3_video_vae_fp16.safetensors",
            "minimax_h3_audio_vae_fp32.safetensors",
        },
        "seedvr2_upscale_1080p.json": {
            "seedvr2_3b_int8_convrot.safetensors",
            "seedvr2_ema_vae_fp16.safetensors",
        },
        "z_image_t2i.json": {
            "z_image_turbo_int8_convrot.safetensors",
            "qwen_3_4b_fp8_mixed.safetensors",
            "ae.safetensors",
        },
        # 单图编辑与多图参考用的是同一套权重，差别只在接了几张输入图。
        "qwen_image_edit_i2i.json": {
            "qwen_image_edit_2511_int8_convrot.safetensors",
            "qwen_2.5_vl_7b_fp8_scaled.safetensors",
            "qwen_image_vae.safetensors",
            "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
        },
        "qwen_image_edit_multiref.json": {
            "qwen_image_edit_2511_int8_convrot.safetensors",
            "qwen_2.5_vl_7b_fp8_scaled.safetensors",
            "qwen_image_vae.safetensors",
            "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
        },
    }

    # 允许出现的非 int8 权重，白名单逐个列举：这两个模型压根没有 int8 文本编码器
    # （ModelScope 上只有 bf16 / fp8 / fp4 三档），官方 int8 模板指定的就是 fp8 那份。
    FP8_TEXT_ENCODERS = {
        "qwen_3_4b_fp8_mixed.safetensors",
        "qwen_2.5_vl_7b_fp8_scaled.safetensors",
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

    @staticmethod
    def _backbones(workflow):
        """独立解出所有 UNETLoader 的权重名，不走被校验代码那套解析。

        UI 格式里 UNETLoader 的 widgets_values 是 [unet_name, weight_dtype]，
        这里只依赖这一条约定。
        """
        nodes = list(workflow.get("nodes") or [])
        for subgraph in (workflow.get("definitions") or {}).get("subgraphs") or []:
            nodes.extend(subgraph.get("nodes") or [])
        return [
            n["widgets_values"][0]
            for n in nodes
            if n.get("type") == "UNETLoader" and n.get("widgets_values")
        ]

    @pytest.mark.parametrize("name", WORKFLOWS)
    def test_backbone_is_int8(self, workflows_dir, name):
        """扩散主干必须是 int8_convrot —— 那 40% 的速度优势就长在这上面。

        判据只落在主干，不落在文本编码器：后者见 FP8_TEXT_ENCODERS 的说明。
        """
        wf = json.loads((workflows_dir / name).read_text(encoding="utf-8"))
        backbones = self._backbones(wf)
        assert backbones, "一个 UNETLoader 都没解出来，这条断言等于没测"
        for weight in backbones:
            assert weight.endswith("_int8_convrot.safetensors"), weight

    @pytest.mark.parametrize("name", WORKFLOWS)
    def test_wrong_clip_type_in_real_workflow_is_caught(self, validator, workflows_dir, name):
        """把真实文件里的 CLIPLoader.type 篡改成错值，必须报出来。

        「正确的文件应通过」那条测不出校验有没有真的在跑——校验整个失效时它照样绿。
        本条从相反方向钉住：篡改后必须变红。
        """
        wf = json.loads((workflows_dir / name).read_text(encoding="utf-8"))
        nodes = list(wf.get("nodes") or [])
        for subgraph in (wf.get("definitions") or {}).get("subgraphs") or []:
            nodes.extend(subgraph.get("nodes") or [])
        clip_loaders = [n for n in nodes if n.get("type") == "CLIPLoader"]
        if not clip_loaders:
            pytest.skip("该工作流没有 CLIPLoader")

        for node in clip_loaders:
            # widgets_values 是 [clip_name, type, device]，把 type 换成一个别的家族的值
            node["widgets_values"] = [
                node["widgets_values"][0],
                "stable_diffusion",
                *node["widgets_values"][2:],
            ]
        issues = validator.validate(wf)
        assert issues, f"{name} 的 CLIPLoader.type 被改错却没报出来"
        assert any("stable_diffusion" in i.message for i in issues)

    @pytest.mark.parametrize("name", WORKFLOWS)
    def test_no_nvfp4_anywhere(self, workflows_dir, name):
        """nvfp4 是硬禁项，连说明文字里都不该留 —— 从模板浏览器新拉的模板默认就是它。"""
        assert "nvfp4" not in (workflows_dir / name).read_text(encoding="utf-8")

    @pytest.mark.parametrize("name", WORKFLOWS)
    def test_only_whitelisted_fp8(self, validator, workflows_dir, name):
        """出现 fp8 的只能是白名单里那两个文本编码器，主干混进 fp8 必须拦下。"""
        wf = json.loads((workflows_dir / name).read_text(encoding="utf-8"))
        used_fp8 = {w for w in validator.referenced_weights(wf) if "fp8" in w}
        assert used_fp8 <= self.FP8_TEXT_ENCODERS, used_fp8 - self.FP8_TEXT_ENCODERS
