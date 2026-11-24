from pathlib import Path

import pytest

from minimax.mobile_workflows import MobileWorkflows
from minimax.sensenova_workflow import SenseNovaWorkflow

ROOT = Path(__file__).resolve().parents[1]


def test_fast_t2i_uses_native_checkpoint_and_four_megapixels():
    g = SenseNovaWorkflow(prompt="猫", seed=73).build()
    assert (
        g["checkpoint"]["inputs"]["ckpt_name"] == "sensenova_u1.6_8b_mot_int8_convrot.safetensors"
    )
    assert g["latent"]["inputs"] == {"width": 2048, "height": 2048, "batch_size": 1}
    assert g["sample"]["inputs"]["steps"] == 8
    assert g["sample"]["inputs"]["seed"] == 73
    assert g["sample"]["inputs"]["cfg"] == 1
    assert g["condition"]["inputs"]["task"] == "image"
    assert "review" not in g


def test_quality_has_no_lora_and_fifty_steps():
    g = SenseNovaWorkflow(prompt="猫", fast=False).build()
    assert "lora" not in g
    assert g["sample"]["inputs"]["steps"] == 50
    assert g["sample"]["inputs"]["cfg"] == 4


def test_correction_is_bounded_and_lazy_and_saves_only_final():
    g = SenseNovaWorkflow(prompt="海报", self_correction=True).build()
    assert g["condition"]["inputs"]["task"] == "self-correction"
    assert g["review"]["inputs"]["task.samples"] == ["sample", 0]
    assert g["review"]["inputs"]["conditioning"] == ["condition", 0]
    assert g["final"]["class_type"] == "ComfySwitchNode"
    assert g["final"]["inputs"] == {
        "switch": ["review", 3],
        "on_false": ["sample", 0],
        "on_true": ["corrected", 0],
    }
    assert g["decode"]["inputs"]["samples"] == ["final", 0]
    assert sum(n["class_type"] == "KSampler" for n in g.values()) == 2
    assert sum(n["class_type"] == "SaveImage" for n in g.values()) == 1


def test_two_reference_order_and_identity_resolution():
    g = MobileWorkflows(ROOT).build(
        "i2i",
        edit_model="sensenova",
        prompt="换蓝衣服",
        target="a.png",
        reference="b.png [output]",
        target_size=(768, 1024),
        prefix="mobile/edit",
    )
    assert g["image1"]["inputs"]["image"] == "a.png"
    assert g["image2"]["inputs"]["image"] == "b.png [output]"
    assert g["references"]["inputs"]["images.image_1"] == ["align1", 0]
    assert g["references"]["inputs"]["images.image_2"] == ["align2", 0]
    assert g["latent"]["inputs"]["width"] == ["size", 0]
    g = MobileWorkflows(ROOT).build(
        "i2i",
        edit_model="sensenova",
        edit_task="identity",
        prompt="街头",
        target="a.png",
        target_size=(768, 1024),
        aspect="landscape",
        prefix="mobile/identity",
    )
    assert isinstance(g["latent"]["inputs"]["width"], int)
    assert "identity" in g["positive"]["inputs"]["text"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"prompt": " "},
        {"width": True},
        {"height": 0},
        {"seed": True},
        {"seed": -1},
        {"image": "../x.png"},
        {"reference": "a.png"},
        {"filename_prefix": "../out"},
        {"fast": 1},
        {"self_correction": "false"},
    ],
)
def test_invalid_values(overrides):
    with pytest.raises(ValueError):
        SenseNovaWorkflow(**{"prompt": "猫", **overrides}).build()


def test_workflow_and_correction_validation():
    assert (
        MobileWorkflows(ROOT).build("sensenova", prompt="猫", prefix="mobile/x")["sample"][
            "inputs"
        ]["steps"]
        == 8
    )
    with pytest.raises(ValueError):
        MobileWorkflows(ROOT).build("z_image", prompt="猫", self_correction=True, prefix="mobile/x")
    with pytest.raises(ValueError):
        MobileWorkflows(ROOT).build("qwen", edit_model="sensenova", prompt="猫", prefix="mobile/x")
