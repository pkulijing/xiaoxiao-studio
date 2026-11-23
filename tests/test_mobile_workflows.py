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
    names = {
        "load": "1",
        "reference": "2",
        "unet": "10",
        "clip": "11",
        "vae": "12",
        "task_lora": "13",
        "shift": "14",
        "cfgnorm": "15",
        "lora": "16",
        "positive": "30",
        "negative": "31",
        "positive_refs": "32",
        "negative_refs": "33",
        "latent": "34",
        "sample": "40",
        "decode": "41",
        "save": "43",
    }
    graph = {
        names[key]: {
            **value,
            "inputs": {
                name: [names[item[0]], item[1]] if isinstance(item, list) else item
                for name, item in value["inputs"].items()
            },
        }
        for key, value in graph.items()
    }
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
    assert graph["1"]["inputs"]["image"] == "mobile/body.png"
    assert graph["2"]["inputs"]["image"] == "mobile/face.png"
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
    text = graph["positive"]["inputs"]["prompt"]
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


@pytest.mark.parametrize("fast,steps,cfg", [(True, 4, 1.0), (False, 40, 3.0)])
def test_i2i_is_single_image_edit_without_portrait_prompt(fast, steps, cfg):
    graph = MobileWorkflows(ROOT).build(
        "i2i",
        prompt="  把天空改为蓝色  ",
        target="mobile/input.png",
        target_size=(1600, 900),
        fast=fast,
        seed=73,
        prefix="mobile/job/result",
    )
    assert graph["positive"]["inputs"]["prompt"] == "把天空改为蓝色"
    assert graph["negative"]["inputs"]["prompt"] == ""
    assert graph["sample"]["inputs"]["steps"] == steps
    assert graph["sample"]["inputs"]["cfg"] == cfg
    assert graph["sample"]["inputs"]["seed"] == 73
    assert graph["clip"]["inputs"]["type"] == "qwen_image"
    assert graph["resize"]["inputs"]["width"] == 1368
    assert graph["resize"]["inputs"]["height"] == 768
    assert graph["save"]["inputs"]["filename_prefix"] == "mobile/job/result"
    assert ("lora" in graph) == fast
    assert len([n for n in graph.values() if n["class_type"] == "LoadImage"]) == 1
    assert all("bfs" not in str(n).lower() for n in graph.values())


@pytest.mark.parametrize(
    "seconds,frames", [(2, 56), (3, 73), (4, 107), (5, 124), (6, 158), (7, 175), (8, 192)]
)
def test_i2v_trims_legal_sampling_length_to_requested_video_and_audio(seconds, frames):
    graph = MobileWorkflows(ROOT).build(
        "i2v",
        prompt="狐狸转头，风声",
        target="mobile/input.png",
        target_size=(720, 1280),
        seconds=seconds,
        seed=73,
        prefix="mobile/job/result",
    )
    assert graph["104"]["inputs"]["length"] == frames
    assert graph["104"]["inputs"]["first_frame"] == ["resize", 0]
    assert (graph["104"]["inputs"]["width"], graph["104"]["inputs"]["height"]) == (576, 1024)
    assert graph["resize"]["inputs"]["crop"] == "disabled"
    assert graph["resize"]["inputs"]["image"] == ["load", 0]
    assert graph["load"]["inputs"]["image"] == "mobile/input.png"
    assert graph["9"]["inputs"]["steps"] == 20
    assert graph["15"]["inputs"]["noise_seed"] == 73
    assert graph["trim_frames"] == {
        "class_type": "ImageFromBatch",
        "inputs": {"image": ["10", 0], "batch_index": 0, "length": seconds * 24},
    }
    assert graph["trim_audio"] == {
        "class_type": "TrimAudioDuration",
        "inputs": {"audio": ["23", 0], "start_index": 0.0, "duration": float(seconds)},
    }
    assert graph["91"]["inputs"]["images"] == ["trim_frames", 0]
    assert graph["91"]["inputs"]["audio"] == ["trim_audio", 0]
    assert graph["91"]["inputs"]["fps"] == 24.0
    assert graph["92"]["inputs"] == {
        "video": ["91", 0],
        "filename_prefix": "mobile/job/result",
        "format": "mp4",
        "codec": {"codec": "h264"},
    }
    assert [n["class_type"] for n in graph.values() if n["class_type"].startswith("Save")] == [
        "SaveVideo"
    ]


def test_i2v_default_is_five_seconds_and_nearest_alignment_does_not_enlarge_image():
    graph = MobileWorkflows(ROOT).build(
        "i2v",
        prompt="转头",
        target="mobile/a.png",
        target_size=(720, 960),
        prefix="mobile/x",
    )
    assert graph["104"]["inputs"]["length"] == 124
    assert graph["trim_frames"]["inputs"]["length"] == 120
    assert (graph["resize"]["inputs"]["width"], graph["resize"]["inputs"]["height"]) == (736, 960)


@pytest.mark.parametrize("seconds", [None, True, False, 1, 9, 2.0, 5.5, "5"])
def test_i2v_rejects_invalid_seconds(seconds):
    with pytest.raises(ValueError, match="2.*8"):
        MobileWorkflows(ROOT).build(
            "i2v",
            prompt="转头",
            target="mobile/a.png",
            target_size=(512, 512),
            seconds=seconds,
            prefix="mobile/x",
        )


def test_seconds_validation_is_video_specific():
    MobileWorkflows(ROOT).build("moss", prompt="猫", seconds=None, prefix="mobile/x")


@pytest.mark.parametrize("workflow", ["i2i", "i2v"])
@pytest.mark.parametrize(
    "changes",
    [
        {"prompt": " "},
        {"target": None},
        {"target": "../a.png"},
        {"target": "/a.png"},
        {"target_size": None},
        {"target_size": (0, 512)},
        {"target_size": (512, True)},
        {"target_size": (512.0, 512)},
        {"target_size": (512,)},
    ],
)
def test_single_image_workflows_reject_missing_instruction_or_unsafe_inputs(workflow, changes):
    options = {
        "prompt": "猫",
        "target": "mobile/a.png",
        "target_size": (512, 512),
        "prefix": "mobile/x",
        **changes,
    }
    with pytest.raises(ValueError):
        MobileWorkflows(ROOT).build(workflow, **options)


@pytest.mark.parametrize("workflow,output", [("i2i", "save"), ("i2v", "92")])
def test_single_image_graph_only_contains_final_output_dependencies(workflow, output):
    graph = MobileWorkflows(ROOT).build(
        workflow, prompt="猫", target="mobile/a.png", target_size=(512, 512), prefix="mobile/x"
    )
    seen = set()

    def visit(key):
        assert key in graph
        seen.add(key)
        for value in graph[key]["inputs"].values():
            if isinstance(value, list):
                assert len(value) == 2 and type(value[1]) is int
                if value[0] not in seen:
                    visit(value[0])

    visit(output)
    assert seen == set(graph)


@pytest.mark.parametrize(
    "size,expected",
    [
        ((4000, 2000), (1024, 512)),
        ((2048, 4096), (512, 1024)),
        ((1, 1), (32, 32)),
        ((1008, 720), (1024, 736)),
    ],
)
def test_i2v_limits_longest_edge_then_aligns_without_crop(size, expected):
    graph = MobileWorkflows(ROOT).build(
        "i2v", prompt="猫", target="mobile/a.png", target_size=size, prefix="mobile/x"
    )
    assert (graph["104"]["inputs"]["width"], graph["104"]["inputs"]["height"]) == expected
    assert graph["resize"]["inputs"]["crop"] == "disabled"


@pytest.mark.parametrize("workflow", ["qwen", "i2i", "i2v"])
def test_output_annotation_is_valid_only_for_image_inputs(workflow):
    graph = MobileWorkflows(ROOT).build(
        workflow,
        prompt="猫",
        target="minimax-mobile/job/a.png [output]",
        reference="minimax-mobile/job/b.png [output]",
        target_size=(1600, 1200),
        prefix="minimax-mobile/next/result",
    )
    loads = [n["inputs"]["image"] for n in graph.values() if n["class_type"] == "LoadImage"]
    assert loads[0] == "minimax-mobile/job/a.png [output]"
    if workflow == "qwen":
        assert loads[1] == "minimax-mobile/job/b.png [output]"


@pytest.mark.parametrize(
    "path",
    [
        "../a.png [output]",
        "/a.png [output]",
        "a/../b.png [output]",
        "a.png [temp]",
        "a.png [input]",
        "a.png [output] [output]",
        "a.png[output]",
        "a.png [output]/b.png",
        "a.png [output]\n",
        "a//b.png [output]",
    ],
)
def test_unsafe_or_unsupported_image_annotations_are_rejected(path):
    with pytest.raises(ValueError):
        MobileWorkflows(ROOT).build(
            "i2i", prompt="猫", target=path, target_size=(32, 24), prefix="mobile/x"
        )


@pytest.mark.parametrize("prefix", ["mobile/x [output]", "mobile/x [input]", "mobile/x [temp]"])
def test_output_prefix_cannot_use_image_annotations(prefix):
    with pytest.raises(ValueError):
        MobileWorkflows(ROOT).build("moss", prompt="猫", prefix=prefix)
