import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openrouter_watch import CatalogueClient

from minimax.llm_settings import LlmSettings
from minimax.model_service_routes import register_model_service_routes
from minimax.model_services import ModelServices
from minimax.origins import Origins

NOW = 1_800_000_000


def raw_model(identifier="vendor/free", *, paid=False, vision=False):
    return {
        "id": identifier,
        "name": identifier,
        "pricing": {"prompt": "1" if paid else "0", "completion": "0"},
        "created": NOW - 10,
        "context_length": 8192,
        "architecture": {
            "input_modalities": ["text", "image"] if vision else ["text"],
            "output_modalities": ["text"],
        },
        "supported_parameters": ["response_format"],
    }


@pytest.fixture
def setup(tmp_path):
    now = [NOW]
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".env.local").write_text("OPENROUTER_API_KEY='test-private-key'\n")
    config = SimpleNamespace(
        repo_root=root, data_dir=tmp_path / "data", clock=lambda: now[0], monotonic=lambda: now[0]
    )
    settings = LlmSettings(root, main_root=root)
    payload = {"data": [raw_model(), raw_model("vendor/paid", paid=True)]}
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json=payload)

    def factory():
        return CatalogueClient(transport=httpx.MockTransport(handle))

    services = []

    def create(**kwargs):
        options = {"settings": settings, "catalogue_factory": factory, **kwargs}
        service = ModelServices(config, **options)
        services.append(service)
        return service

    yield SimpleNamespace(
        create=create, payload=payload, now=now, calls=calls, config=config, settings=settings
    )
    for service in services:
        service.close()


def refresh(service):
    service.refresh()
    service.wait_for_refresh(2)
    return service.status()["catalogue"]


def test_catalogue_uses_package_and_restores_snapshot(setup):
    service = setup.create()
    first = refresh(service)
    assert first["counts"] == {"total": 2, "free": 1, "stealth": 0}
    assert first["events"] == []
    assert first["free_candidates"][0]["id"] == "vendor/free"
    assert first["reports"][0]["first_seen"] == datetime.fromtimestamp(NOW, UTC).isoformat()
    setup.now[0] += 10
    setup.payload["data"].append(raw_model("vendor/new"))
    second = refresh(service)
    assert any(e["type"] == "added" and e["model_id"] == "vendor/new" for e in second["events"])
    restored = setup.create().status()["catalogue"]
    assert restored["counts"]["free"] == 2
    assert restored["events"] == second["events"]
    assert restored["stale"] is False


def test_failure_keeps_previous_success_and_is_stale(setup):
    service = setup.create()
    before = refresh(service)
    setup.payload["data"] = []
    failed = refresh(service)
    assert failed["checked_at"] == before["checked_at"]
    assert failed["counts"] == before["counts"]
    assert failed["error"] and failed["stale"]
    assert "test-private-key" not in json.dumps(failed)


def test_manual_refresh_is_singleflight_and_periodic_only_when_stale(setup):
    entered, release = threading.Event(), threading.Event()

    def blocking(request):
        entered.set()
        assert release.wait(2)
        return httpx.Response(200, json=setup.payload)

    service = setup.create(
        catalogue_factory=lambda: CatalogueClient(transport=httpx.MockTransport(blocking))
    )
    service.refresh()
    assert entered.wait(1)
    thread = service._refresh_thread
    service.refresh()
    assert service._refresh_thread is thread
    release.set()
    service.wait_for_refresh(2)
    assert not service.refresh_if_stale()
    setup.now[0] += 21600
    assert service.refresh_if_stale()
    service.wait_for_refresh(2)


def test_settings_accept_only_discovered_free_text_models_and_derive_vision(setup):
    setup.payload["data"].append(raw_model("vendor/eyes", vision=True))
    service = setup.create()
    refresh(service)
    with pytest.raises(ValueError, match="免费"):
        service.save_settings({"model": "vendor/paid"})
    with pytest.raises(ValueError, match="免费"):
        service.save_settings({"model": "vendor/unknown"})
    result = service.save_settings(
        {"model": "vendor/eyes", "provider": "openrouter", "policy": "free_only"}
    )
    assert result["vision"] is True
    assert result["model"] == "vendor/eyes"
    with pytest.raises(ValueError):
        service.save_settings({"model": "vendor/eyes", "vision": False})


def test_key_check_is_fixed_endpoint_and_never_exposes_error_or_key(setup):
    requests = []

    def transport(request):
        requests.append(request)
        return httpx.Response(401, json={"error": {"message": "test-private-key"}})

    service = setup.create(key_transport=httpx.MockTransport(transport))
    result = service.check_connection()
    assert result == {"available": False, "error": "OpenRouter 密钥无效或已过期"}
    assert str(requests[0].url) == "https://openrouter.ai/api/v1/key"
    assert requests[0].headers["Authorization"] == "Bearer test-private-key"
    assert "test-private-key" not in json.dumps(result)


def test_key_check_requires_well_formed_success_not_just_http_200(setup):
    service = setup.create(
        key_transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"error": "bad"}))
    )
    assert service.check_connection()["available"] is False


def test_trial_uses_current_policy_filters_origin_and_caps_history(setup):
    sources = []

    class Source:
        def __init__(self, values):
            sources.append(values)
            self.last_usage = {
                "model": "vendor/free",
                "requested_model": "openrouter/free",
                "fallback": False,
                "cost_usd": None,
                "elapsed_seconds": 0.1,
            }

        def _stream(self, messages, max_tokens, check, *, wait_budget):
            assert max_tokens == 512 and wait_budget == 60
            check()
            yield "回答"

    service = setup.create(llm_factory=Source)
    for origin in ["development", "user"]:
        with Origins.using(origin):
            result = service.try_model("问题")
        assert result["origin"] == origin and result["text"] == "回答"
        assert result["usage"]["model"] == "vendor/free"
    assert len(service.status()["trials"]) == 1
    assert service.status(origin="development")["trials"][0]["origin"] == "development"
    assert len(service.status(origin="all")["trials"]) == 2
    assert sources[0]["OPENROUTER_API_KEY"] == "test-private-key"
    assert "test-private-key" not in json.dumps(service.status(origin="all"))
    assert len(setup.create(llm_factory=Source).status(origin="all")["trials"]) == 2
    for _ in range(20):
        service.try_model("问题")
    assert len(service.status(origin="all")["trials"]) == 20


def test_trial_failure_and_concurrency_do_not_leak_exception_or_key(setup):
    class Source:
        def __init__(self, values):
            self.last_usage = {}

        def _stream(self, *args, **kwargs):
            raise RuntimeError("test-private-key")

    service = setup.create(llm_factory=Source)
    result = service.try_model("hello")
    assert result["status"] == "failed"
    assert "test-private-key" not in json.dumps(result)
    service._trial_lock.acquire()
    try:
        with pytest.raises(ValueError, match="试用"):
            service.try_model("hello")
    finally:
        service._trial_lock.release()
    for prompt in ["", " " * 10, "a" * 2001]:
        with pytest.raises(ValueError):
            service.try_model(prompt)


def test_route_json_errors_never_echo_submitted_key(setup):
    service = setup.create()
    app = FastAPI()
    register_model_service_routes(app, SimpleNamespace(model_services=service))

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": str(error)}, status_code=409)

    with TestClient(app) as client:
        response = client.post(
            "/api/model-services/settings", json={"api_key": ["test-private-key"]}
        )
        assert response.status_code == 409
        assert "test-private-key" not in response.text
        assert client.get("/api/model-services").json()["settings"]["key_configured"]
        assert (
            client.post(
                "/api/model-services/try", json={"prompt": "x", "model": "paid/unlisted"}
            ).status_code
            == 409
        )


@pytest.mark.parametrize("field", ["provider", "policy", "model", "api_key"])
@pytest.mark.parametrize("value", [[], {}])
def test_settings_invalid_json_types_are_value_errors(setup, field, value):
    service = setup.create()
    with pytest.raises(ValueError):
        service.save_settings({field: value})


def test_future_cache_is_stale_and_scheduler_uses_cache_expiry(setup):
    service = setup.create()
    refresh(service)
    setup.now[0] += 5 * 3600
    assert service._next_refresh_delay() == 3600
    setup.now[0] = NOW - 1
    assert service.status()["catalogue"]["stale"]
    assert service._next_refresh_delay() == 0


def test_close_does_not_publish_late_catalogue(setup):
    entered, release = threading.Event(), threading.Event()

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def close(self):
            release.set()

        def fetch(self):
            entered.set()
            assert release.wait(2)
            from openrouter_watch import Model

            return [Model.from_dict(raw_model())]

    service = setup.create(catalogue_factory=Client)
    service.refresh()
    assert entered.wait(1)
    service.close()
    service.wait_for_refresh(1)
    assert not service.snapshot.exists()
    assert service.status()["catalogue"]["checked_at"] is None


def test_corrupt_snapshot_is_preserved_and_reports_unavailable(setup):
    path = setup.config.data_dir / "models" / "catalogue.json"
    path.parent.mkdir(parents=True)
    path.write_text("{corrupt")
    service = setup.create()
    assert service.status()["catalogue"]["error"]
    refresh(service)
    assert path.read_text() == "{corrupt"


def test_key_check_success_validates_current_key_shape(setup):
    service = setup.create(
        key_transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200, json={"data": {"label": "private label", "is_free_tier": True, "usage": 0}}
            )
        )
    )
    assert service.check_connection() == {"available": True, "error": None}
    assert "private label" not in json.dumps(service.status())


def test_refresh_accepts_valid_catalogue_with_no_free_candidates(setup):
    setup.payload["data"] = [raw_model("vendor/paid", paid=True)]
    service = setup.create()
    report = refresh(service)
    assert report["counts"] == {"total": 1, "free": 0, "stealth": 0}
    assert report["free_candidates"] == []
    assert report["error"] is None


def test_partial_trial_error_preserves_text_without_replaying(setup):
    class Source:
        def __init__(self, values):
            self.last_usage = {"model": "vendor/free"}

        def _stream(self, *args, **kwargs):
            yield "已收到片段"
            raise ValueError("test-private-key")

    result = setup.create(llm_factory=Source).try_model("hello")
    assert result["status"] == "failed" and result["text"] == "已收到片段"
    assert "test-private-key" not in json.dumps(result)


def test_catalogue_groups_and_settings_enforce_vision_required_language_optional(setup):
    audio = raw_model("vendor/audio")
    audio["architecture"]["output_modalities"] = ["audio", "text"]
    setup.payload["data"].extend([raw_model("vendor/eyes", vision=True), audio])
    service = setup.create()
    report = refresh(service)
    assert [m["id"] for m in report["free_groups"]["language"]] == ["vendor/free"]
    assert [m["id"] for m in report["free_groups"]["vision"]] == ["vendor/eyes"]
    for body in (
        {"vision_model": "vendor/free"},
        {"vision_model": ""},
        {"vision_model": "vendor/eyes", "language_model": "vendor/eyes"},
        {"vision_model": "vendor/audio"},
    ):
        with pytest.raises(ValueError):
            service.save_settings(body)
    result = service.save_settings({"vision_model": "vendor/eyes", "language_model": "vendor/free"})
    assert result["vision_model"] == "vendor/eyes" and result["model"] == "vendor/free"
    result = service.save_settings({"vision_model": "vendor/eyes", "language_model": ""})
    assert result["language_model"] is None and result["model"] == "vendor/eyes"


def test_trial_chooses_configured_role_and_enforces_explicit_candidate_group(setup):
    from minimax.llm_policy import resolve_llm

    setup.payload["data"].append(raw_model("vendor/eyes", vision=True))
    chosen = []

    class Source:
        def __init__(self, values):
            self.resolved = resolve_llm(values)
            chosen.append((self.resolved["route"], self.resolved["model"]))
            self.last_usage = {"model": self.resolved["model"]}

        def _stream(self, *args, **kwargs):
            yield "测试"

    service = setup.create(llm_factory=Source)
    refresh(service)
    service.save_settings({"vision_model": "vendor/eyes", "language_model": "vendor/free"})
    assert service.try_model("hello", route="vision")["route"] == "vision"
    service.try_model("hello", route="language")
    assert chosen == [("vision", "vendor/eyes"), ("language", "vendor/free")]
    for route, model in (("vision", "vendor/free"), ("language", "vendor/eyes"), ("invalid", None)):
        with pytest.raises(ValueError):
            service.try_model("hello", route=route, model=model)
