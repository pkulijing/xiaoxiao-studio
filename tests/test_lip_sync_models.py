import json

from minimax.lip_sync_models import H3_NODES, lip_sync_models


def resources(root):
    from minimax.h3_workflow import H3TextToVideo

    for subdir, name in [
        ("diffusion_models", H3TextToVideo.unet_name),
        ("text_encoders", H3TextToVideo.clip_name),
        ("vae", H3TextToVideo.video_vae),
        ("vae", H3TextToVideo.audio_vae),
    ]:
        p = root / "models/MiniMax-H3" / subdir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"weight")
    manifest = root / "configs/flashhead-models.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps([{"path": "models/soulx-test.bin"}]))
    (root / "models/soulx-test.bin").write_bytes(b"weight")
    for rel in [
        "third_party/SoulX-FlashHead/.venv/bin/python",
        "third_party/SoulX-FlashHead/generate_video.py",
    ]:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"source")
        p.chmod(0o755)


class Gateway:
    def __init__(self, nodes):
        self.nodes = nodes

    def request(self, method, path):
        assert (method, path) == ("GET", "/object_info")
        return dict.fromkeys(self.nodes, {})


def test_models_report_real_registration_and_different_limits(tmp_path):
    resources(tmp_path)
    models = lip_sync_models(tmp_path, Gateway(H3_NODES))
    assert [m["id"] for m in models] == ["soulx", "h3"]
    assert [m["capabilities"]["max_seconds"] for m in models] == [60, 20]
    assert all(m["available"] for m in models)
    missing = lip_sync_models(tmp_path, Gateway(set(H3_NODES) - {"MiniMaxH3AddGuide"}))
    assert missing[1]["available"] is False
    assert "节点" in missing[1]["reason"]


def test_missing_resources_do_not_guess_readiness(tmp_path):
    models = lip_sync_models(tmp_path, Gateway(H3_NODES))
    assert not any(m["available"] for m in models)
