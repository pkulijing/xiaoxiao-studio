"""资产选择直接引用原图，不创建新的上传文件。"""

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileService
from tests.test_mobile_service import complete, image_bytes, job_payload
from tests.test_mobile_service import setup as setup


def output_image(config, fake, service):
    job = complete(config, fake, service, service.submit(job_payload()))
    image = job["outputs"][0]
    path = service.file_path(image["id"])
    path.write_bytes(image_bytes((1600, 1200)))
    service.db.execute("UPDATE files SET width=1600,height=1200 WHERE id=?", (image["id"],))
    service.db.commit()
    return service._register("output", service._file(image["id"])["path"], 1600, 1200)


@pytest.mark.parametrize("kind", ["input", "output"])
def test_reuse_keeps_original_identity_bytes_dimensions_and_inventory(setup, kind):
    config, fake, service = setup
    image = (
        service.upload(image_bytes(), "input.png")
        if kind == "input"
        else output_image(config, fake, service)
    )
    path = service.file_path(image["id"])
    before = path.stat()
    content = path.read_bytes()
    files = set(config.comfy_dir.rglob("*.png"))
    count = service.db.execute("SELECT count(*) FROM files").fetchone()[0]
    if kind == "output":
        assert (image["width"], image["height"]) == (1600, 1200)
    # 选择已有图片不再受上传体积上限影响。
    config.max_bytes = 1
    for _ in range(3):
        assert service.reuse(image["id"]) == image
    assert service.file_path(image["id"]).samefile(path)
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert path.read_bytes() == content
    assert set(config.comfy_dir.rglob("*.png")) == files
    assert service.db.execute("SELECT count(*) FROM files").fetchone()[0] == count


@pytest.mark.parametrize("workflow", ["qwen", "i2i", "i2v"])
def test_output_is_submitted_directly_and_survives_restart(setup, workflow):
    config, fake, service = setup
    output = output_image(config, fake, service)
    reference = service.upload(image_bytes(), "reference.png")
    selected = service.reuse(output["id"])
    job = service.submit(
        job_payload(workflow=workflow, target_id=selected["id"], reference_id=reference["id"])
    )
    assert job["status"] == "queued"
    graph = fake.sent[-1]["prompt"]
    loads = [
        node["inputs"]["image"] for node in graph.values() if node["class_type"] == "LoadImage"
    ]
    row = service._file(output["id"])
    assert loads[0] == f"minimax-mobile/{row['path']} [output]"
    if workflow == "qwen":
        assert loads[1] == f"minimax-mobile/{reference['name']}"
    assert output["id"] in {image["id"] for image in job["inputs"]}
    restored = MobileService(config, fake)
    try:
        assert output["id"] in {image["id"] for image in restored.get_job(job["id"])["inputs"]}
        assert restored.reuse(output["id"]) == output
    finally:
        restored.close()


@pytest.mark.parametrize("state", ["deleted", "missing", "symlink"])
def test_reuse_and_submission_reject_unavailable_original(setup, state):
    config, fake, service = setup
    output = output_image(config, fake, service)
    path = service.file_path(output["id"])
    if state == "deleted":
        service._delete_file(output["id"])
    elif state == "missing":
        path.unlink()
    else:
        outside = config.data_dir / "outside.png"
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
    with pytest.raises((KeyError, ValueError)):
        service.reuse(output["id"])
    with pytest.raises((KeyError, ValueError)):
        service.submit(job_payload(workflow="i2i", target_id=output["id"]))


def test_reuse_api_returns_original_id_without_inserting_files(setup):
    config, fake, service = setup
    output = output_image(config, fake, service)
    token, csrf = service.new_session()
    with TestClient(create_app(config, fake, poll=False)) as client:
        client.cookies.set("mobile_session", token)
        response = client.post(f"/api/files/{output['id']}/reuse", headers={"X-CSRF-Token": csrf})
        assert response.status_code == 200
        assert response.json() == output
        assert len(service.assets_page()["assets"]) == 1
