import json

import httpx
import pytest

from minimax.video_benchmark import VideoBenchmark


def test_benchmark_main_entry_marks_development_and_resumes_without_resubmit(tmp_path):
    submitted = []

    def respond(request):
        assert request.headers["X-MiniMax-Origin"] == "development"
        if request.url.path == "/api/jobs" and request.method == "POST":
            submitted.append(request.content)
        identifier = (
            json.loads(request.content)["id"]
            if request.method == "POST"
            else request.url.path.rsplit("/", 1)[-1]
        )
        return httpx.Response(
            200,
            json={
                "id": identifier,
                "origin": "development",
                "status": "completed",
                "outputs": [{"id": "output"}],
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(respond),
        base_url="http://test",
        headers={"X-MiniMax-Origin": "development"},
    ) as client:
        bench = VideoBenchmark(client, tmp_path, sleep=lambda _: None)
        bench.job("near", {"workflow": "i2v", "video_model": "h3"})
        VideoBenchmark(client, tmp_path, sleep=lambda _: None).job(
            "near", {"workflow": "i2v", "video_model": "h3"}
        )
        assert len(submitted) == 1
        with pytest.raises(ValueError, match="参数"):
            bench.job("near", {"workflow": "i2v", "video_model": "flash_q4"})


def test_ambiguous_submit_is_saved_and_not_retried(tmp_path):
    calls = []

    def respond(request):
        calls.append(request.method)
        if request.method == "POST":
            raise httpx.ReadTimeout("lost response")
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(respond), base_url="http://test") as client:
        bench = VideoBenchmark(client, tmp_path)
        with pytest.raises(httpx.ReadTimeout):
            bench.job("one", {"workflow": "i2v"})
        with pytest.raises(httpx.HTTPStatusError):
            VideoBenchmark(client, tmp_path).job("one", {"workflow": "i2v"})
    assert calls == ["POST", "GET"]


def test_wrong_backend_id_is_not_business_success(tmp_path):
    with (
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "id": "wrong",
                        "origin": "development",
                        "status": "completed",
                        "outputs": [{"id": "output"}],
                    },
                )
            ),
            base_url="http://test",
        ) as client,
        pytest.raises(ValueError, match="任务ID"),
    ):
        VideoBenchmark(client, tmp_path).job("one", {"workflow": "i2v"})
