from pathlib import Path

import pytest

from minimax.h3_image_workflow import H3ImageWorkflow
from minimax.mobile_workflows import MobileWorkflows

ROOT = Path(__file__).resolve().parents[1]


def test_native_four_megapixel_graph_uses_six_step_image_checkpoint():
    graph = H3ImageWorkflow(ROOT, prompt="一只猫", enhance=False, seed=73).build()
    condition = graph["4"]["inputs"]
    assert (condition["width"], condition["height"]) == (2048, 2048)
    assert condition["prompt"] == "一只猫"
    assert graph["6"]["inputs"] == {
        "model": ["1", 0],
        "positive": ["4", 0],
        "negative": ["5", 0],
        "latent_image": ["4", 1],
        "seed": 73,
        "steps": 6,
        "cfg": 1.0,
        "sampler_name": "euler",
        "scheduler": "simple",
        "denoise": 1.0,
    }
    assert graph["1"]["inputs"]["unet_name"] == "minimax_h3_image_pruned_int8_convrot.safetensors"
    assert graph["3"]["inputs"]["vae_name"] == "minimax_h3_image_vae_fp16.safetensors"
    assert not any(
        n["class_type"] in {"LoraLoaderModelOnly", "TextGenerateV2"} for n in graph.values()
    )


def test_two_reference_order_is_shared_by_local_expander_and_image_conditioning():
    graph = H3ImageWorkflow(
        ROOT,
        prompt="图1换成图2的毛衣",
        image="assets/a.png [output]",
        reference="assets/b.png",
        width=768,
        height=1024,
        filename_prefix="mobile/out",
    ).build()
    assert graph["9"]["inputs"]["image"] == "assets/a.png [output]"
    assert graph["10"]["inputs"]["image"] == "assets/b.png"
    for index, node in enumerate(("16", "10"), 1):
        assert graph["4"]["inputs"][f"images.image_{index}"] == [node, 0]
        assert graph["12"]["inputs"][f"images.image{index}"] == [node, 0]
    assert (graph["4"]["inputs"]["width"], graph["4"]["inputs"]["height"]) == (["17", 0], ["17", 1])
    assert "图1换成图2的毛衣" in graph["12"]["inputs"]["prompt"]
    assert "{input text}" not in graph["12"]["inputs"]["prompt"]
    assert graph["4"]["inputs"]["prompt"] == ["13", 0]
    assert graph["13"]["inputs"]["key"] == "expanded_caption"
    assert graph["8"]["inputs"]["filename_prefix"] == "mobile/out"


@pytest.mark.parametrize(
    "overrides",
    [
        {"prompt": " "},
        {"width": True},
        {"height": 0},
        {"seed": -1},
        {"seed": True},
        {"image": "../private.png"},
        {"reference": "b.png"},
        {"filename_prefix": "../out"},
        {"enhance": "yes"},
        {"width": 1000000, "height": 1},
    ],
)
def test_invalid_input_is_rejected_before_building(overrides):
    with pytest.raises(ValueError):
        H3ImageWorkflow(ROOT, **{"prompt": "猫", **overrides}).build()


def test_mobile_entrypoints_use_real_h3_builder_without_changing_qwen_default():
    builder = MobileWorkflows(ROOT)
    t2i = builder.build("h3_image", prompt="猫", aspect="landscape", prefix="mobile/t2i")
    assert (t2i["4"]["inputs"]["width"], t2i["4"]["inputs"]["height"]) == (2720, 1536)
    edit = builder.build(
        "i2i",
        edit_model="h3_image",
        prompt="换蓝衣服",
        target="a.png",
        reference="b.png",
        target_size=(768, 1024),
        prefix="mobile/edit",
    )
    assert edit["10"]["inputs"]["image"] == "b.png"
    with pytest.raises(ValueError, match="图片编辑"):
        builder.build("i2v", edit_model="h3_image", prompt="猫", prefix="mobile/x")


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "{}",
        '{"expanded_caption":null}',
        '{"expanded_caption":123}',
        '{"expanded_caption":" "}',
        "not json",
    ],
)
def test_missing_or_empty_expansion_is_not_a_valid_caption(text):
    with pytest.raises(ValueError, match="扩写"):
        H3ImageWorkflow.expanded_caption({"outputs": {"14": {"text": [text]}}})


def test_native_caption_extraction_accepts_nonempty_json_inside_code_fences():
    record = {
        "outputs": {"14": {"text": ['```json\n{"expanded_caption":" A blue sweater. "}\n```']}}
    }
    assert H3ImageWorkflow.expanded_caption(record) == "A blue sweater."


@pytest.mark.parametrize(
    "size,ratio", [((1024, 1024), "1:1"), ((1024, 576), "16:9"), ((768, 1024), "3:4")]
)
def test_requested_canvas_ratio_is_forwarded_to_local_expander(size, ratio):
    graph = H3ImageWorkflow(
        ROOT, prompt="坐在桌前", width=size[0], height=size[1], enhance=True
    ).build()
    assert f"User Aspect Ratio Selection: {ratio}" in graph["12"]["inputs"]["prompt"]
