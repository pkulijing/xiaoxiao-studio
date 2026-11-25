"""样片观看与下载保持网站认证，并支持播放器分段读取。"""

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import setup as setup


@pytest.mark.parametrize("film", ["bipartisan", "bipartisan-full", "bipartisan-v2"])
def test_preview_auth_missing_file_range_and_allowlist(setup, film):
    config, fake, _ = setup
    folder = config.data_dir / "productions" / film
    folder.mkdir(parents=True)
    (folder / "preview.mp4").write_bytes(b"0123456789")
    (folder / "private.txt").write_text("not served")
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.get(f"/api/films/{film}").status_code == 401
        assert client.get(f"/api/films/{film}/preview.mp4").status_code == 401
        client.post("/api/login", json={"password": "test-password"})
        page = client.get(f"/api/films/{film}")
        assert page.status_code == 200
        assert "虚构政治讽刺" in page.text
        assert f"/api/films/{film}/preview.mp4" in page.text
        video = client.get(f"/api/films/{film}/preview.mp4", headers={"Range": "bytes=2-5"})
        assert video.status_code == 206
        assert video.content == b"2345"
        assert video.headers["content-type"] == "video/mp4"
        assert client.get(f"/api/films/{film}/private.txt").status_code == 404
        assert client.get(f"/api/films/{film}/master.mp4").status_code == 404
        assert client.get(f"/api/films/{film}/project.json").status_code == 404
