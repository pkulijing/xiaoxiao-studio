"""H3图片网站入口、参考图归属和历史兼容。"""

import pytest

from minimax.mobile_service import MobileService
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


def test_h3_t2i_has_no_image_input_and_preserves_workflow_history(setup):
    config, fake, service = setup
    job = service.submit(job_payload(workflow="h3_image"))
    assert job["inputs"] == []
    assert fake.sent[-1]["prompt"]["4"]["class_type"] == "MiniMaxH3ImageConditioning"
    completed = complete_h3(config, fake, service, job)
    assert completed["outputs"][0]["media_type"] == "image/png"
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["workflow"] == "h3_image"
    restored.close()


def test_h3_edit_references_are_protected_and_second_image_is_optional(setup):
    config, fake, service = setup
    a = service.upload(image_bytes(), "a.png")
    b = service.upload(image_bytes(), "b.png")
    job = service.submit(
        job_payload(workflow="i2i", edit_model="h3_image", target_id=a["id"], reference_id=b["id"])
    )
    assert {i["id"] for i in job["inputs"]} == {a["id"], b["id"]}
    assert job["edit_model"] == "h3_image"
    assert job["fast"] is False
    graph = fake.sent[-1]["prompt"]
    assert graph["4"]["inputs"]["images.image_2"] == ["10", 0]
    assert (
        service.db.execute("SELECT COUNT(*) FROM refs WHERE job=?", (job["id"],)).fetchone()[0] == 2
    )
    assert complete_h3(config, fake, service, job)["status"] == "completed"


def test_h3_invalid_optional_reference_is_rejected_before_submit(setup):
    _, fake, service = setup
    a = service.upload(image_bytes(), "a.png")
    with pytest.raises((KeyError, ValueError)):
        service.submit(
            job_payload(
                workflow="i2i", edit_model="h3_image", target_id=a["id"], reference_id="missing"
            )
        )
    assert fake.sent == []


def complete_h3(config, fake, service, job, expansion='{"expanded_caption":"A red fox."}'):
    folder = config.comfy_dir / "output" / "minimax-mobile" / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "result_00001_.png").write_bytes(image_bytes())
    fake.records[job["id"]] = {
        "status": {"completed": True, "status_str": "success"},
        "outputs": {
            "14": {"text": [expansion]},
            "8": {
                "images": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.png",
                    }
                ]
            },
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    return service.get_job(job["id"])


@pytest.mark.parametrize("expansion", ["", "{}", '{"expanded_caption":""}'])
@pytest.mark.parametrize("workflow", ["h3_image", "i2i"])
def test_empty_expansion_does_not_become_a_completed_website_image(setup, expansion, workflow):
    config, fake, service = setup
    options = {}
    if workflow == "i2i":
        options = {
            "edit_model": "h3_image",
            "target_id": service.upload(image_bytes(), "a.png")["id"],
        }
    job = service.submit(job_payload(workflow=workflow, **options))
    result = complete_h3(config, fake, service, job, expansion=expansion)
    assert result["status"] == "failed"
    assert "扩写" in result["error"]
    assert result["outputs"] == []
