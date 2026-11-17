import json

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_music import music as music
from tests.test_mobile_service import setup as setup
from tests.test_music_comparison_api import comparison as comparison
from tests.test_music_comparison_api import complete


def login(client):
    response = client.post("/api/login", json={"password": "test-password"})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def test_independent_reviewers_keep_original_rating_and_blind_metadata(comparison):
    config, fake, service, _ = comparison
    identifier = complete(comparison)
    baseline = dict.fromkeys(("clarity", "bass", "treble", "separation", "overall"), 4)
    route = f"/api/music/comparison/{identifier}/rating"
    with TestClient(create_app(config, fake, poll=False)) as owner:
        assert owner.get("/api/music/comparison/blind").status_code == 401
        owner_headers = login(owner)
        assert owner.put(route, headers=owner_headers, json=baseline).status_code == 200
        first, second = TestClient(owner.app), TestClient(owner.app)
        try:
            headers_a, headers_b = login(first), login(second)
            assert first.get("/api/music/comparison/blind").json()["reviewer"] is None
            for client, headers, nickname in ((first, headers_a, "甲"), (second, headers_b, "乙")):
                response = client.post(
                    "/api/music/comparison/reviewer", headers=headers, json={"nickname": nickname}
                )
                assert response.status_code == 200, response.text
                assert response.json()["nickname"] == nickname
                assert "httponly" in response.headers["set-cookie"].lower()
            blind_a = first.get("/api/music/comparison/blind").json()
            sample = blind_a["samples"][0]
            assert sample["duration"] == 30
            assert sample["music_rating"] == {}
            encoded = json.dumps(blind_a)
            for forbidden in (
                "music_engine",
                "music_model",
                "music_precision",
                "HeartMuLa",
                "heartmula3",
                "seed",
            ):
                assert forbidden not in encoded
            own_route = f"/api/music/comparison/blind/{identifier}/rating"
            low = dict.fromkeys(baseline, 1)
            high = {**dict.fromkeys(baseline, 5), "melody": 5}
            assert first.put(own_route, headers=headers_a, json=low).json() == low
            assert second.put(own_route, headers=headers_b, json=high).json() == high
            assert (
                first.get("/api/music/comparison/blind").json()["samples"][0]["music_rating"] == low
            )
            assert (
                second.get("/api/music/comparison/blind").json()["samples"][0]["music_rating"]
                == high
            )
            assert service.get_job(identifier)["music_rating"] == baseline
            summary = owner.get("/api/music/comparison/reviews").json()
            assert {r["nickname"] for r in summary["reviewers"]} == {"原评审", "甲", "乙"}
            assert summary["models"][0]["count"] == 3
            download = first.get(
                sample["original_url"] + "?download=true", headers={"Range": "bytes=0-43"}
            )
            assert download.status_code == 206
            assert len(download.content) == 44
            assert "sample-" in download.headers["content-disposition"]
            assert "HeartMuLa" not in download.headers["content-disposition"]
            assert first.get("/api/music/comparison/blind/files/not-in-case").status_code == 404
        finally:
            first.close()
            second.close()


def test_blind_rating_requires_identity_and_preserves_optional_melody(comparison):
    config, fake, _, _ = comparison
    identifier = complete(comparison)
    scores = dict.fromkeys(("clarity", "bass", "treble", "separation", "overall"), 3)
    with TestClient(create_app(config, fake, poll=False)) as client:
        headers = login(client)
        route = f"/api/music/comparison/blind/{identifier}/rating"
        assert client.put(route, headers=headers, json=scores).status_code == 409
        assert (
            client.post(
                "/api/music/comparison/reviewer", headers=headers, json={"nickname": " "}
            ).status_code
            == 409
        )
        profile = client.post(
            "/api/music/comparison/reviewer", headers=headers, json={"nickname": "测试者"}
        ).json()
        assert client.put(route, json=scores).status_code == 403
        full = {**scores, "melody": 5}
        assert client.put(route, headers=headers, json=full).json() == full
        assert client.put(route, headers=headers, json=scores).json() == full
        assert client.put(route, headers=headers, json={**scores, "melody": None}).json() == scores
        assert (
            client.put(route, headers=headers, json={**scores, "reviewer_id": "other"}).status_code
            == 409
        )
        renamed = client.post(
            "/api/music/comparison/reviewer", headers=headers, json={"nickname": "新昵称"}
        ).json()
        assert renamed["id"] == profile["id"]
        assert (
            client.get("/api/music/comparison/blind").json()["samples"][0]["music_rating"] == scores
        )


def test_invitation_grants_only_blind_access_and_can_be_revoked(comparison):
    config, fake, service, _ = comparison
    identifier = complete(comparison)
    raw = service.get_job(identifier)["music_source_id"]
    with TestClient(create_app(config, fake, poll=False)) as owner:
        owner_headers = login(owner)
        created = owner.post("/api/music/comparison/invites", headers=owner_headers)
        assert created.status_code == 200, created.text
        invitation = created.json()
        guest = TestClient(owner.app)
        try:
            assert guest.get("/api/music/comparison/blind").status_code == 401
            claimed = guest.post(
                "/api/music/comparison/invite-login", json={"token": invitation["token"]}
            )
            assert claimed.status_code == 200, claimed.text
            assert "httponly" in claimed.headers["set-cookie"].lower()
            headers = {"X-CSRF-Token": claimed.json()["csrf_token"]}
            assert guest.get("/api/music/comparison/blind/session").json()["authenticated"] is True
            assert guest.get("/api/music/comparison/blind").status_code == 200
            assert guest.get(f"/api/music/comparison/blind/files/{raw}").status_code == 200
            for path in (
                "/api/jobs",
                "/api/music/comparison",
                "/api/music/comparison/reviews",
                f"/api/files/{raw}",
            ):
                assert guest.get(path).status_code == 401
            assert guest.post("/api/music/comparison/invites", headers=headers).status_code == 401
            assert (
                guest.post("/api/music/comparison/reviewer", json={"nickname": "访客"}).status_code
                == 403
            )
            assert (
                guest.post(
                    "/api/music/comparison/reviewer", headers=headers, json={"nickname": "访客"}
                ).status_code
                == 200
            )
            assert (
                owner.delete(
                    f"/api/music/comparison/invites/{invitation['id']}", headers=owner_headers
                ).status_code
                == 200
            )
            assert guest.get("/api/music/comparison/blind").status_code == 401
            assert guest.get("/api/music/comparison/blind/session").json()["authenticated"] is False
            assert owner.get("/api/music/comparison").status_code == 200
        finally:
            guest.close()
