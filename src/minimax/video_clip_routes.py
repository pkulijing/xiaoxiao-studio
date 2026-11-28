"""与媒体上传共用登录、CSRF 和流式请求体限额的视频截取接口。"""

from fastapi import FastAPI, Form, HTTPException, UploadFile

from minimax.audio_source_routes import SourceTooLargeError
from minimax.video_clip import VideoClip


def register_video_clip_routes(app: FastAPI, service) -> None:
    @app.post("/api/video/clip")
    def clip(
        start: float = Form(...),
        end: float = Form(...),
        file: UploadFile | None = None,
        source_id: str | None = Form(None),
    ):
        try:
            return VideoClip(service).create(
                start,
                end,
                stream=file.file if file else None,
                filename=file.filename if file else None,
                source_id=source_id,
            )
        except SourceTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            if file:
                file.file.close()
