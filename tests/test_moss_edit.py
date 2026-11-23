"""MOSS 编辑图的参考条件与尺寸契约，不加载模型。"""

import pytest

from minimax.moss_edit import MossEdit


def test_default_uses_selected_hq_quality_profile():
    graph = MossEdit(image="portrait.png", prompt="只修改人物的衣服").build()
    assert graph["8"]["inputs"]["lora_name"] == "MOSS-Image-Edit/armV5.safetensors"
    assert graph["6"]["inputs"]["edit_format"] == "ai-toolkit"
    assert graph["11"]["inputs"]["steps"] == 50


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (1024, 576, (1024, 576)),
        (1200, 1600, (768, 1024)),
        (777, 1024, (784, 1024)),
        (64, 64, (64, 64)),
        (1, 100, (16, 96)),
    ],
)
def test_output_dimensions(width, height, expected):
    graph = MossEdit(
        image="portrait.png", prompt="换成蓝色上衣", width=width, height=height
    ).build()
    latent = next(n for n in graph.values() if n["class_type"] == "EmptyFlux2LatentImage")
    assert (latent["inputs"]["width"], latent["inputs"]["height"]) == expected
    assert latent["inputs"]["batch_size"] == 1


@pytest.mark.parametrize(
    "variant,layout,steps,cfg",
    [
        ("chinoll", "Moss-Image-Edit", 30, 4.0),
        ("hq", "ai-toolkit", 50, 3.0),
    ],
)
def test_edit_graph_connects_both_conditions_and_quality_sampler(variant, layout, steps, cfg):
    graph = MossEdit(image="portrait.png", prompt="换成蓝色上衣", variant=variant, seed=123).build()
    conditions = {k: n for k, n in graph.items() if n["class_type"] == "TextEncodeMOSSImageEdit"}
    assert len(conditions) == 2
    for node in conditions.values():
        assert node["inputs"]["edit_format"] == layout
        assert node["inputs"]["images.image_0"] == ["5", 0]
        assert node["inputs"]["vae"] == ["3", 0]
    assert graph["2"]["inputs"]["type"] == "moss_image"
    assert graph["9"]["inputs"]["single_layers"] == "22"
    sampler = graph["11"]["inputs"]
    assert (sampler["steps"], sampler["cfg"], sampler["seed"]) == (steps, cfg, 123)
    assert sampler["positive"] == ["6", 0]
    assert sampler["negative"] == ["7", 0]
    assert sampler["denoise"] == 1
    loras = [n for n in graph.values() if n["class_type"] == "LoraLoaderModelOnly"]
    assert len(loras) == 1
    assert "Lightning" not in loras[0]["inputs"]["lora_name"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"image": "../secret.png"},
        {"image": "/tmp/secret.png"},
        {"prompt": " "},
        {"width": 0},
        {"height": True},
        {"seed": -1},
        {"seed": True},
        {"variant": "unknown"},
        {"filename_prefix": "../out"},
    ],
)
def test_rejects_invalid_inputs(kwargs):
    with pytest.raises(ValueError):
        MossEdit(**({"image": "portrait.png", "prompt": "换上衣"} | kwargs)).build()


def test_can_reuse_an_output_without_copy():
    graph = MossEdit(image="minimax-mobile/job/portrait.png [output]", prompt="换上衣").build()
    assert graph["4"]["inputs"]["image"] == "minimax-mobile/job/portrait.png [output]"


def test_two_references_reach_both_moss_conditions_and_keep_output_paths():
    graph = MossEdit(
        image="base.png",
        reference="refs/head.png [output]",
        reference_size=(400, 800),
        prompt="Replace head using Picture 2",
    ).build()
    assert graph["14"]["inputs"]["image"] == "refs/head.png [output]"
    assert graph["15"]["inputs"]["width"] == 400
    assert graph["15"]["inputs"]["height"] == 800
    for key in ("6", "7"):
        assert graph[key]["inputs"]["images.image_0"] == ["5", 0]
        assert graph[key]["inputs"]["images.image_1"] == ["15", 0]
    assert "14" not in MossEdit(image="base.png", prompt="Change shirt").build()


@pytest.mark.parametrize(
    "reference", ["../secret.png", "/tmp/secret.png", "bad.png [output] [output]"]
)
def test_moss_rejects_invalid_second_image(reference):
    with pytest.raises(ValueError):
        MossEdit(image="base.png", reference=reference, prompt="Edit").build()
