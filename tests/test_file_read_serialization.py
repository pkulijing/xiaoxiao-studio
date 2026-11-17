"""并行画廊请求必须通过共享连接锁读取文件元数据。"""

import sqlite3
import threading

from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup


def test_download_metadata_read_is_serialized_with_other_database_operations(setup, monkeypatch):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    with TestClient(app) as client:
        service = app.state.service
        csrf = client.post("/api/login", json={"password": config.password}).json()["csrf_token"]
        uploaded = client.post(
            "/api/files",
            files={"file": ("photo.png", image_bytes())},
            headers={"x-csrf-token": csrf},
        ).json()
        original_lock, connection = service.lock, service.db
        local = threading.local()

        class TrackedLock:
            def __enter__(self):
                original_lock.acquire()
                local.depth = getattr(local, "depth", 0) + 1
                return self

            def __exit__(self, *args):
                local.depth -= 1
                original_lock.release()

        class GuardedConnection:
            def execute(self, sql, parameters=()):
                # 将共享 SQLite 连接不允许交错的运行前提显式输入测试。
                if sql.startswith("SELECT * FROM files WHERE id=") and not getattr(
                    local, "depth", 0
                ):
                    raise sqlite3.InterfaceError("unserialized file metadata read")
                return connection.execute(sql, parameters)

            def __getattr__(self, name):
                return getattr(connection, name)

        with monkeypatch.context() as patch:
            patch.setattr(service, "lock", TrackedLock())
            patch.setattr(service, "db", GuardedConnection())
            response = client.get(f"/api/files/{uploaded['id']}?download=true")
        assert response.status_code == 200
        assert response.content == image_bytes()
        assert "attachment" in response.headers["content-disposition"]
