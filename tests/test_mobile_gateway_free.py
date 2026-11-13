import httpx
import pytest

from minimax.mobile_service import MobileGateway


def test_native_free_empty_success_does_not_relax_other_response_contracts(monkeypatch):
    client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b""))
    monkeypatch.setattr(
        "minimax.mobile_service.httpx.Client",
        lambda **kwargs: client(transport=transport, **kwargs),
    )
    gateway = MobileGateway("http://comfy.invalid")
    assert gateway.request("POST", "/free", {"unload_models": True}) == {}
    with pytest.raises(ValueError):
        gateway.request("GET", "/queue")
