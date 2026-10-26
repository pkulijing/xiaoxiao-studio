"""守护用户实际打开的 UI 工作流及其快速/慢速分支。"""

import json
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[1] / "configs/workflows/qwen_image_edit_i2i.json"
LORA = "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"


@pytest.fixture
def graph():
    workflow = json.loads(WORKFLOW.read_text(encoding="utf-8"))
    subgraph = workflow["definitions"]["subgraphs"][0]
    instance = next(n for n in workflow["nodes"] if n["type"] == subgraph["id"])
    return instance, subgraph


def test_ui_defaults_to_lightning(graph):
    instance, subgraph = graph
    widgets = [i["name"] for i in instance["inputs"] if "widget" in i]
    assert instance["widgets_values"][widgets.index("value")] is True
    boolean = next(n for n in subgraph["nodes"] if n["type"] == "PrimitiveBoolean")
    assert boolean["widgets_values"] == [True]


@pytest.mark.parametrize("fast, steps, cfg", [(True, 4, 1.0), (False, 40, 3.0)])
def test_sampler_branches_are_wired_to_lightning_toggle(graph, fast, steps, cfg):
    instance, subgraph = graph
    nodes = {n["id"]: n for n in subgraph["nodes"]}
    links = {link["id"]: link for link in subgraph["links"]}
    sampler = next(n for n in nodes.values() if n["type"] == "KSampler")
    toggle = next(n for n in nodes.values() if n["type"] == "PrimitiveBoolean")

    def source(node, name):
        inp = next(i for i in node["inputs"] if i["name"] == name)
        link = links[inp["link"]]
        assert link["target_id"] == node["id"]
        assert link["target_slot"] == node["inputs"].index(inp)
        assert link["origin_slot"] == 0
        return nodes[link["origin_id"]]

    def selected(name):
        switch = source(sampler, name)
        assert switch["type"] == "ComfySwitchNode"
        assert source(switch, "switch") == toggle
        return source(switch, "on_true" if fast else "on_false")

    # 提升开关必须真正连到控制三个分支的 Boolean，不能只看 widgets 中的布尔值。
    value = next(i for i in toggle["inputs"] if i["name"] == "value")
    incoming = links[value["link"]]
    assert incoming["origin_id"] == subgraph["inputNode"]["id"]
    exposed = subgraph["inputs"][incoming["origin_slot"]]
    assert exposed["name"] == "value"
    assert incoming["id"] in exposed["linkIds"]
    assert next(i for i in instance["inputs"] if i["name"] == "value")["link"] is None

    assert selected("steps")["widgets_values"][0] == steps
    assert selected("cfg")["widgets_values"][0] == cfg
    model = selected("model")
    if fast:
        assert model["type"] == "LoraLoaderModelOnly"
        assert model["widgets_values"] == [LORA, 1]
        widget_names = [i["name"] for i in instance["inputs"] if "widget" in i]
        assert instance["widgets_values"][widget_names.index("lora_name")] == LORA
        model = source(model, "model")
    assert model["type"] == "CFGNorm"
    assert source(model, "model")["type"] == "ModelSamplingAuraFlow"
