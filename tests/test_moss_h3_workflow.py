"""守护首图数据依赖、独立随机种子与音视频同源。"""

import json
from pathlib import Path

import pytest

from minimax.moss_h3_workflow import MossH3Workflow

ROOT = Path(__file__).parents[1]
BASE = ROOT / "configs/workflows"


def test_api_contract():
    api = MossH3Workflow().build()
    assert api["104"]["inputs"]["first_frame"] == ["123", 0]
    assert api["120"]["inputs"]["image"] == ["1008", 0]
    assert api["104"]["inputs"]["width"] == ["124", 0]
    assert api["104"]["inputs"]["height"] == ["124", 1]
    assert api["1009"]["inputs"]["images"] == ["1008", 0]
    assert api["1006"]["inputs"] == {"width": 1024, "height": 576, "batch_size": 1}
    assert api["1002"]["inputs"]["type"] == "moss_image"
    assert api["13"]["inputs"]["type"] == "minimax"
    assert api["1007"]["inputs"]["seed"] == api["15"]["inputs"]["noise_seed"] == 42
    assert api["1007"]["inputs"]["steps"] == 25
    assert api["1007"]["inputs"]["cfg"] == 2.5
    assert api["1007"]["inputs"]["sampler_name"] == "er_sde"
    assert api["9"]["inputs"]["steps"] == 20
    assert api["17"]["inputs"]["sampler_name"] == "res_multistep"
    assert api["10"]["inputs"]["samples"] == api["23"]["inputs"]["samples"] == ["14", 0]
    assert api["91"]["inputs"]["audio"] == ["23", 0]
    assert api["91"]["inputs"]["fps"] == 24
    assert api["111"]["inputs"]["value"] == 2
    assert api["104"]["inputs"]["length"] == ["107", 1]
    assert api["107"]["inputs"]["values.a"] == ["111", 0]
    assert not {
        "ResolutionSelector",
        "ImageScaleToTotalPixels",
        "TextGenerate",
        "SkipLayerGuidanceDiTSimple",
    } & {n["class_type"] for n in api.values()}
    for node in api.values():
        for value in node["inputs"].values():
            if isinstance(value, list):
                assert value[0] in api


def test_changes_to_video_do_not_change_moss():
    first = MossH3Workflow().build()
    second = MossH3Workflow(video_prompt="耳朵微动，风声", video_seed=123, seconds=3).build()
    assert first["104"]["inputs"]["prompt"] != second["104"]["inputs"]["prompt"]
    for key in first:
        if int(key) >= 1000:
            assert first[key] == second[key]


def test_committed_ui_and_api_match():
    api = json.loads((BASE / "moss_h3_t2i_i2v_api.json").read_text())
    ui = json.loads((BASE / "moss_h3_t2i_i2v.json").read_text())
    assert api == MossH3Workflow().build()
    nodes = {n["id"]: n for n in ui["nodes"]}
    links = {link[0]: link for link in ui["links"]}
    for node_id, node in api.items():
        actual = nodes[int(node_id)]
        assert actual["type"] == node["class_type"]
        for name, value in node["inputs"].items():
            if isinstance(value, list):
                socket = next(i for i in actual["inputs"] if i["name"] == name)
                link = links[socket["link"]]
                assert link[1:3] == [int(value[0]), value[1]]
            else:
                assert actual["widgets_values_named"][name] == value
    assert nodes[1007]["widgets_values"][1] == "fixed"
    assert nodes[15]["widgets_values"][1] == "fixed"
    assert "图片画面描述" in nodes[1004]["title"]
    assert "负向" in nodes[1005]["title"]
    assert "视频动作与声音" in nodes[104]["title"]
    for link_id, origin, slot, target, target_slot, kind in ui["links"]:
        assert nodes[origin]["outputs"][slot]["type"] == kind
        assert link_id in nodes[origin]["outputs"][slot]["links"]
        assert nodes[target]["inputs"][target_slot]["link"] == link_id


@pytest.mark.parametrize(
    ("size", "expected"), [(1024, 1024), (576, 576), (720, 736), (719, 704), (752, 768), (1, 32)]
)
@pytest.mark.parametrize(("node_id", "slot"), [("121", 0), ("122", 1)])
def test_nearest_32_expression(size, expected, node_id, slot):
    api = MossH3Workflow().build()
    node = api[node_id]
    assert node["class_type"] == "ComfyMathExpression"
    assert node["inputs"]["values.a"] == ["120", slot]
    result = eval(node["inputs"]["expression"], {"__builtins__": {}, "max": max}, {"a": size})
    assert result == expected


def test_explicit_alignment_is_only_resize_and_preserves_original():
    api = MossH3Workflow().build()
    assert api["123"] == {
        "class_type": "ImageScale",
        "inputs": {
            "image": ["1008", 0],
            "upscale_method": "lanczos",
            "width": ["121", 1],
            "height": ["122", 1],
            "crop": "disabled",
        },
    }
    assert api["124"] == {"class_type": "GetImageSize", "inputs": {"image": ["123", 0]}}
    assert api["1009"]["inputs"]["images"] == ["1008", 0]
    assert [key for key, node in api.items() if node["class_type"] == "ImageScale"] == ["123"]


@pytest.mark.parametrize(
    ("original", "aligned"),
    [((720, 1280), (736, 1280)), ((1280, 720), (1280, 736)), ((1024, 576), (1024, 576))],
)
def test_portrait_and_landscape_alignment(original, aligned):
    api = MossH3Workflow().build()
    result = tuple(
        eval(api[node_id]["inputs"]["expression"], {"__builtins__": {}, "max": max}, {"a": size})
        for node_id, size in zip(("121", "122"), original, strict=True)
    )
    assert result == aligned


def test_alignment_ui_has_distinct_identity():
    ui = MossH3Workflow().build_ui()
    assert ui["id"] == "9e4486e9-734d-48dd-9923-d5b9ab027b46"
