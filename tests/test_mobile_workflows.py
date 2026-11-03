import json
from pathlib import Path

import pytest

from minimax.mobile_workflows import MobileWorkflows

ROOT = Path(__file__).resolve().parents[1]


def test_moss_matches_verified_api_graph():
    expected = json.loads((ROOT / "configs/moss_benchmark/A-seed42-api.json").read_text())
    expected["4"]["inputs"]["text"] = "一只猫"
    expected["9"]["inputs"]["filename_prefix"] = "mobile/job/result"
    actual = MobileWorkflows(ROOT).build("moss", prompt="一只猫", prefix="mobile/job/result")
    assert actual == expected


@pytest.mark.parametrize(
    "aspect,size", [("square", (1024, 1024)), ("landscape", (1024, 576)), ("portrait", (768, 1024))]
)
def test_moss_aspects_seed_and_fresh_graph(aspect, size):
    builder = MobileWorkflows(ROOT)
    graph = builder.build("moss", prompt="猫", aspect=aspect, seed=123, prefix="mobile/x")
    assert (graph["6"]["inputs"]["width"], graph["6"]["inputs"]["height"]) == size
    assert graph["7"]["inputs"]["seed"] == 123
    graph["1"]["inputs"]["unet_name"] = "changed"
    assert (
        builder.build("moss", prompt="猫", prefix="mobile/y")["1"]["inputs"]["unet_name"]
        != "changed"
    )


@pytest.mark.parametrize("fast", [True, False])
def test_qwen_matches_verified_ui_parameters_and_links(fast):
    ui = json.loads((ROOT / "configs/workflows/qwen_bfs_head_swap.json").read_text())
    nodes = {str(node["id"]): node for node in ui["nodes"]}
    graph = MobileWorkflows(ROOT).build(
        "qwen",
        prompt="",
        target="mobile/body.png",
        reference="mobile/face.png",
        fast=fast,
        seed=73,
        prefix="mobile/job/result",
    )
    fields = {
        "10": ["unet_name", "weight_dtype"],
        "11": ["clip_name", "type", "device"],
        "12": ["vae_name"],
        "13": ["lora_name", "strength_model"],
        "14": ["shift"],
        "15": ["strength", "pre_cfg"],
        "16": ["lora_name", "strength_model"],
        "30": ["prompt"],
        "31": ["prompt"],
        "32": ["reference_latents_method"],
        "33": ["reference_latents_method"],
    }
    for key, names in fields.items():
        if key == "16" and not fast:
            assert key not in graph
            continue
        assert graph[key]["class_type"] == nodes[key]["type"]
        for name, value in zip(names, nodes[key]["widgets_values"], strict=True):
            assert graph[key]["inputs"][name] == value
    assert graph["1"]["inputs"] == {"image": "mobile/body.png"}
    assert graph["2"]["inputs"] == {"image": "mobile/face.png"}
    for key in ("30", "31"):
        assert graph[key]["inputs"]["image1"] == ["1", 0]
        assert graph[key]["inputs"]["image2"] == ["2", 0]
        assert "image3" not in graph[key]["inputs"]
    for _, source, slot, dest, input_slot, _ in ui["links"]:
        if str(dest) not in graph:
            continue
        name = nodes[str(dest)]["inputs"][input_slot]["name"]
        if str(source) in graph:
            assert graph[str(dest)]["inputs"][name] == [str(source), slot]
    sampler = graph["40"]["inputs"]
    assert sampler["model"] == (["16", 0] if fast else ["15", 0])
    assert sampler["steps"] == nodes["23" if fast else "22"]["widgets_values"][0]
    assert sampler["cfg"] == nodes["26" if fast else "25"]["widgets_values"][0]
    assert sampler["seed"] == 73
    assert [sampler[k] for k in ("sampler_name", "scheduler", "denoise")] == nodes["40"][
        "widgets_values"
    ][4:]
    assert graph["43"]["inputs"]["filename_prefix"] == "mobile/job/result"
    assert set(graph) == {
        "1",
        "2",
        "10",
        "11",
        "12",
        "13",
        "14",
        "15",
        "30",
        "31",
        "32",
        "33",
        "34",
        "40",
        "41",
        "43",
    } | ({"16"} if fast else set())


def test_qwen_optional_instruction_appends_to_identity_prompt():
    graph = MobileWorkflows(ROOT).build(
        "qwen",
        prompt="保持微笑",
        target="mobile/a.png",
        reference="mobile/b.png",
        prefix="mobile/x",
    )
    text = graph["30"]["inputs"]["prompt"]
    assert text.startswith("head_swap: Use Picture 1 as the base.")
    assert text.endswith("\n保持微笑")


@pytest.mark.parametrize(
    "workflow,kwargs",
    [
        ("moss", {"prompt": ""}),
        ("moss", {"prompt": "  "}),
        ("unknown", {}),
        ("qwen", {}),
        ("qwen", {"target": "a.png"}),
        ("qwen", {"target": "../a.png", "reference": "b.png"}),
        ("qwen", {"target": "/a.png", "reference": "b.png"}),
        ("moss", {"aspect": "huge"}),
        ("moss", {"seed": -1}),
        ("moss", {"seed": 2**64}),
        ("moss", {"seed": True}),
        ("moss", {"prefix": "../bad"}),
        ("moss", {"prefix": "/bad"}),
        ("moss", {"prefix": "mobile/%date%"}),
        ("moss", {"prefix": ""}),
    ],
)
def test_invalid_input_is_rejected(workflow, kwargs):
    options = {"prompt": "猫", "prefix": "mobile/x", **kwargs}
    with pytest.raises(ValueError):
        MobileWorkflows(ROOT).build(workflow, **options)


@pytest.mark.parametrize("workflow", ["moss", "qwen"])
def test_graph_has_only_one_output_and_no_dead_nodes(workflow):
    graph = MobileWorkflows(ROOT).build(
        workflow, prompt="猫", target="mobile/a.png", reference="mobile/b.png", prefix="mobile/x"
    )
    outputs = [key for key, node in graph.items() if node["class_type"] == "SaveImage"]
    assert len(outputs) == 1
    seen = set()

    def visit(key):
        assert key in graph
        assert key not in seen
        seen.add(key)
        for value in graph[key]["inputs"].values():
            if isinstance(value, list):
                assert len(value) == 2 and value[1] == 0
                if value[0] not in seen:
                    visit(value[0])

    visit(outputs[0])
    assert seen == set(graph)
    assert all(
        node["class_type"] not in {"PreviewImage", "SaveVideo", "CreateVideo"}
        for node in graph.values()
    )
