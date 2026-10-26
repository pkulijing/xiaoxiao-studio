"""直接校验交付给侧栏的 JSON；不连接网络或推理服务。"""

import json
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / "configs/workflows"


class Graph:
    def __init__(self, filename):
        self.data = json.loads((WORKFLOWS / filename).read_text())
        self.nodes = {node["id"]: node for node in self.data["nodes"]}
        self.links = {link[0]: link for link in self.data["links"]}

    def typed(self, kind):
        return [node for node in self.nodes.values() if node["type"] == kind]

    def source(self, node, name):
        port = next(port for port in node["inputs"] if port["name"] == name)
        return self.nodes[self.links[port["link"]][1]]

    def value(self, node, fast):
        if node["type"] == "PrimitiveBoolean":
            return fast
        if node["type"] == "ComfySwitchNode":
            assert self.source(node, "switch")["type"] == "PrimitiveBoolean"
            return self.value(self.source(node, "on_true" if fast else "on_false"), fast)
        if node["type"].startswith("Primitive"):
            return node["widgets_values"][0]
        return node


@pytest.mark.parametrize("filename", ["reactor_face_swap.json", "qwen_bfs_head_swap.json"])
def test_graph_connections_are_bidirectionally_consistent(filename):
    graph = Graph(filename)
    assert not graph.data.get("definitions", {}).get("subgraphs")
    for link_id, source_id, output_slot, target_id, input_slot, kind in graph.links.values():
        source = graph.nodes[source_id]
        target = graph.nodes[target_id]
        assert source["outputs"][output_slot]["type"] == kind
        assert target["inputs"][input_slot]["type"] == kind
        assert target["inputs"][input_slot]["link"] == link_id
        assert link_id in source["outputs"][output_slot]["links"]
    for node in graph.nodes.values():
        for slot, port in enumerate(node.get("inputs", [])):
            if port.get("link") is not None:
                assert graph.links[port["link"]][3:5] == [node["id"], slot]
        for slot, port in enumerate(node.get("outputs", [])):
            for link_id in port.get("links") or []:
                assert graph.links[link_id][1:3] == [node["id"], slot]


def test_reactor_body_and_identity_are_not_reversed():
    graph = Graph("reactor_face_swap.json")
    swap = graph.typed("ReActorFaceSwap")[0]
    assert "图一" in graph.source(swap, "input_image")["title"]
    assert "图二" in graph.source(swap, "source_image")["title"]
    assert swap["widgets_values"] == [
        True,
        "inswapper_128.onnx",
        "retinaface_resnet50",
        "none",
        1.0,
        0.5,
        "no",
        "no",
        "0",
        "0",
        1,
    ]
    for kind in ("SaveImage", "PreviewImage"):
        output = graph.typed(kind)[0]
        assert graph.source(output, "images") == swap
        port = next(p for p in output["inputs"] if p["name"] == "images")
        assert graph.links[port["link"]][2] == 0  # SWAPPED_IMAGE，不能保存 ORIGINAL_IMAGE。


def test_bfs_defaults_to_verified_fast_mode():
    graph = Graph("qwen_bfs_head_swap.json")
    assert graph.typed("PrimitiveBoolean")[0]["widgets_values"] == [True]
    for switch in graph.typed("ComfySwitchNode"):
        assert switch["widgets_values"] == [True]
    sampler = graph.typed("KSampler")[0]
    assert sampler["widgets_values"][2:4] == [4, 1]


def test_bfs_image_order_and_latent_use_body_image():
    graph = Graph("qwen_bfs_head_swap.json")
    encoders = graph.typed("TextEncodeQwenImageEditPlus")
    assert len(encoders) == 2
    body = graph.source(encoders[0], "image1")
    identity = graph.source(encoders[0], "image2")
    assert "图一" in body["title"]
    assert "图二" in identity["title"]
    for encoder in encoders:
        assert graph.source(encoder, "image1") == body
        assert graph.source(encoder, "image2") == identity
    assert graph.source(graph.typed("VAEEncode")[0], "pixels") == body
    assert any(e["widgets_values"][0].startswith("head_swap:") for e in encoders)


@pytest.mark.parametrize("fast,steps,cfg", [(False, 20, 2.5), (True, 4, 1.0)])
def test_bfs_mode_switch_keeps_model_steps_and_cfg_together(fast, steps, cfg):
    graph = Graph("qwen_bfs_head_swap.json")
    sampler = graph.typed("KSampler")[0]
    controls = {
        graph.source(graph.source(sampler, name), "switch")["id"]
        for name in ("model", "steps", "cfg")
    }
    assert len(controls) == 1
    assert sampler["widgets_values"][4:] == ["euler", "simple", 1.0]
    assert graph.value(graph.source(sampler, "steps"), fast) == steps
    assert graph.value(graph.source(sampler, "cfg"), fast) == cfg
    model = graph.value(graph.source(sampler, "model"), fast)
    if fast:
        assert model["type"] == "LoraLoaderModelOnly"
        assert model["widgets_values"] == [
            "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
            1.0,
        ]
        model = graph.source(model, "model")
    assert model["type"] == "CFGNorm"
    model = graph.source(model, "model")
    assert model["type"] == "ModelSamplingAuraFlow"
    assert model["widgets_values"] == [1.0]
    model = graph.source(model, "model")
    assert model["type"] == "LoraLoaderModelOnly"
    assert model["widgets_values"] == [
        "bfs_head_v5_2511_merged_version_rank_16_fp16.safetensors",
        1.0,
    ]
    model = graph.source(model, "model")
    assert model["type"] == "UNETLoader"
    assert model["widgets_values"][0] == "qwen_image_edit_2511_int8_convrot.safetensors"
    assert graph.typed("CLIPLoader")[0]["widgets_values"][1] == "qwen_image"
    assert graph.typed("VAELoader")[0]["widgets_values"] == ["qwen_image_vae.safetensors"]


def test_existing_single_image_entry_still_defaults_to_lightning():
    data = json.loads((WORKFLOWS / "qwen_image_edit_i2i.json").read_text())
    entry = next(n for n in data["nodes"] if any(p["name"] == "value" for p in n.get("inputs", [])))
    widgets = [port["name"] for port in entry["inputs"] if "widget" in port]
    # 最后 seed 含附加 control_after_generate；开关位于它之前，不受附加 widget 影响。
    assert entry["widgets_values"][widgets.index("value")] is True
