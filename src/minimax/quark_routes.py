"""复用主站认证与 CSRF 的夸克资料入口。"""

from typing import Literal

from fastapi.responses import FileResponse
from pydantic import BaseModel, Field


class QuarkTaskRequest(BaseModel):
    kind: Literal["login", "account", "share", "save", "browse", "download"]
    url: str = Field(default="", max_length=2048)
    passcode: str = Field(default="", max_length=64)
    parent_fid: str = Field(default="0", max_length=512)
    page: int = Field(default=1, ge=1, le=100000)
    fids: list[str] = Field(default_factory=list, max_length=100)
    source_id: str = Field(default="", max_length=64)
    token: str = Field(default="", max_length=4096)


def register_quark_routes(app, service):
    @app.get("/api/quark")
    def snapshot():
        return service.quark.snapshot()

    @app.post("/api/quark/tasks")
    def submit(body: QuarkTaskRequest):
        return service.quark.submit(**body.model_dump())

    @app.post("/api/quark/tasks/{task_id}/stop")
    def stop(task_id: str):
        return service.quark.stop(task_id)

    @app.get("/api/quark/files/{file_id}")
    def download(file_id: str):
        path, name = service.quark.file(file_id)
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=name,
            content_disposition_type="attachment",
        )
