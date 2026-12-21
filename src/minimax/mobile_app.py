"""供手机访问的同源网页与受限 API。"""

import asyncio
import hmac
import threading
from contextlib import asynccontextmanager, suppress
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.formparsers import MultiPartException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from minimax.audio_reference import AudioReference
from minimax.audio_reference_routes import register_audio_reference_routes
from minimax.audio_source_routes import register_audio_source_routes
from minimax.audio_tools import AudioTools
from minimax.audio_tools_routes import register_audio_tools_routes
from minimax.film_routes import register_film_routes
from minimax.mobile_service import MobileConfig, MobileService
from minimax.model_service_routes import register_model_service_routes
from minimax.prompt_optimization_routes import register_prompt_optimization_routes
from minimax.quark_routes import register_quark_routes
from minimax.video_clip_routes import register_video_clip_routes
from minimax.voice_call_routes import register_voice_call_routes


class SegmentRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    seconds: Literal[5, 10]


class JobRequest(BaseModel):
    id: str
    workflow: str
    prompt: str = Field(default="", max_length=8000)
    aspect: str = "square"
    seed: int | None = Field(default=None, ge=0, le=4294967295, strict=True)
    target_id: str | None = None
    reference_id: str | None = None
    audio_format: Literal["mp3", "wav"] = "mp3"
    audio_model: str | None = None
    lip_sync_model: str | None = None
    language: str = Field(default="Chinese", max_length=64)
    voice: str = Field(default="", max_length=2000)
    instruct: str = Field(default="", max_length=2000)
    reference_text: str = Field(default="", max_length=8000)
    conversion_mode: str = "preserve"
    fast: bool = True
    self_correction: bool = Field(default=False, strict=True)
    edit_model: Literal["qwen", "moss", "h3_image", "sensenova"] = "qwen"
    edit_task: Literal["edit", "identity"] = "edit"
    seconds: int = Field(default=5, ge=2, le=8, strict=True)
    video_model: Literal["h3", "sulphur3_int8", "flash_int8", "flash_q8", "flash_q4"] = "h3"
    video_steps: int | None = Field(default=None, strict=True)
    segments: list[SegmentRequest] | None = Field(default=None, min_length=1, max_length=30)
    continuity: Literal["tail", "reference"] = "tail"
    live_source: Literal["text", "llm"] = "text"
    persona: str | None = Field(default=None, max_length=4000)
    voice_mode: Literal["description", "reference"] | None = None
    music_mode: Literal["song", "instrumental"] = "song"
    music_engine: Literal["ace", "minimax3", "yue2", "heartmula3"] = "heartmula3"
    comparison_case: str | None = Field(default=None, max_length=100)
    music_seconds: int = Field(default=60, ge=30, le=180, strict=True)
    lyrics: str = Field(default="", max_length=6000)
    bpm: int = Field(default=120, ge=10, le=300, strict=True)
    music_language: Literal["zh", "en", "yue", "ja", "ko", "unknown"] = "zh"
    music_key: str = Field(default="C major", max_length=16)
    music_timesignature: Literal["2", "3", "4", "6"] = "4"


class LongVideoAction(BaseModel):
    action: Literal["stop", "resume", "redo"]
    index: int | None = Field(default=None, ge=0, le=29, strict=True)


class HeadSwapAction(BaseModel):
    action: Literal["stop", "resume"]


class DeleteRequest(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class OriginChangeRequest(DeleteRequest):
    kind: Literal["jobs", "files"]
    origin: Literal["user", "development"]


class ChatTurnRequest(BaseModel):
    id: str
    text: str = Field(min_length=1, max_length=500)


class ChatInterruptRequest(BaseModel):
    id: str


class LoginRequest(BaseModel):
    password: str = Field(max_length=1024)


def create_app(config: MobileConfig, gateway=None, *, poll=True):
    service = MobileService(config, gateway)
    from minimax.music_comparison import register_music_comparison_routes

    # 路由仍受下方统一认证和CSRF中间件保护。
    music_routes = register_music_comparison_routes
    stopped = threading.Event()

    @asynccontextmanager
    async def lifespan(app):
        async def watch():
            while not stopped.is_set():
                await asyncio.to_thread(service.refresh, stopped)
                await asyncio.to_thread(service.gpu.tick)
                for _ in range(20):
                    if stopped.is_set():
                        return
                    await asyncio.sleep(0.1)

        if poll:
            service.result_names.start()
            service.model_services.start()
        task = asyncio.create_task(watch()) if poll else None
        progress_task = asyncio.create_task(service.progress.run()) if poll else None
        try:
            yield
        finally:
            stopped.set()
            if progress_task:
                progress_task.cancel()
                with suppress(asyncio.CancelledError):
                    await progress_task
            if task:
                await task
            service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service
    register_quark_routes(app, service)
    register_film_routes(app, config)
    music_routes(app, service)

    @app.get("/api/result-names")
    def result_names(origin: Literal["user", "development", "all"] = "user"):
        return service.result_names.status(origin)

    @app.post("/api/result-names/retry")
    def retry_result_names(origin: Literal["user", "development", "all"] = "user"):
        return service.result_names.retry(origin)

    @app.get("/api/music/capabilities")
    def music_capabilities():
        return service.music_capabilities()

    @app.get("/api/video/capabilities")
    def video_capabilities():
        return service.video_capabilities()

    @app.get("/api/motion-transfer/capabilities")
    def motion_transfer_capabilities():
        return service.motion_transfer_capabilities()

    register_audio_reference_routes(app, service)
    register_audio_source_routes(app, service)
    register_audio_tools_routes(app, service)
    register_video_clip_routes(app, service)
    register_voice_call_routes(app, service)
    register_prompt_optimization_routes(app, service)
    register_model_service_routes(app, service)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(config.allowed_hosts))
    attempts = {}

    @app.post("/api/lip-sync/release")
    def release_lip_sync():
        state = release_resources()
        return {"message": "空闲模型资源已确认释放，下次生成会重新加载。", "gpu": state}

    def release_resources():
        try:
            return service.gpu.release()
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/gpu")
    def gpu_status():
        return service.gpu.snapshot()

    @app.post("/api/gpu/release")
    def release_gpu():
        return release_resources()

    @app.get("/api/lip-sync/models")
    def lip_sync_models():
        return {"models": service.lip_sync.models()}

    @app.get("/api/live-avatars/capabilities")
    def live_capabilities():
        return service.live_avatar.capabilities()

    @app.post("/api/live-avatars")
    def live_submit(body: JobRequest):
        return public_job(service.live_avatar.submit(body.model_dump()))

    @app.post("/api/live-avatars/{job_id}/stop")
    def live_stop(job_id: str):
        return public_job(service.live_avatar.stop(job_id))

    @app.post("/api/avatar-chats/{job_id}/turns")
    def chat_send(job_id: str, body: ChatTurnRequest):
        return public_job(service.avatar_chat.send(job_id, body.model_dump()))

    @app.post("/api/avatar-chats/{job_id}/interrupt")
    def chat_interrupt(job_id: str, body: ChatInterruptRequest):
        return public_job(service.avatar_chat.interrupt(job_id, body.id))

    @app.post("/api/avatar-chats/{job_id}/end")
    def chat_end(job_id: str):
        return public_job(service.avatar_chat.end(job_id))

    @app.middleware("http")
    async def protect(request: Request, call_next):
        upload_too_large = False

        async def response():
            if request.url.path.startswith("/api/"):
                csrf = service.session(request.cookies.get("mobile_session"))
                if not csrf and service.music_reviews.allowed_guest(
                    request.method, request.url.path
                ):
                    csrf = service.music_reviews.guest_session(
                        request.cookies.get("music_review_invite")
                    )
                public = request.url.path in {
                    "/api/session",
                    "/api/login",
                    "/api/music/comparison/blind/session",
                    "/api/music/comparison/invite-login",
                }
                if not public and not csrf:
                    return JSONResponse({"detail": "请先登录"}, status_code=401)
                if request.method not in {"GET", "HEAD", "OPTIONS"}:
                    origin = request.headers.get("origin")
                    if origin and urlsplit(origin).netloc != request.headers.get("host"):
                        return JSONResponse({"detail": "拒绝跨来源操作"}, status_code=403)
                    if request.url.path not in {
                        "/api/login",
                        "/api/music/comparison/invite-login",
                    } and (
                        not csrf
                        or not hmac.compare_digest(request.headers.get("x-csrf-token", ""), csrf)
                    ):
                        return JSONResponse({"detail": "请刷新页面后重试"}, status_code=403)
                    if request.url.path in {
                        "/api/audio/reference",
                        "/api/audio/source",
                        "/api/audio/tools/convert",
                        "/api/audio/tools/merge",
                        "/api/video-head-swaps/source",
                        "/api/video/clip",
                    }:
                        # UploadFile 原生落临时文件；仅计数，不把长媒体额外缓存进内存。
                        receive = request._receive
                        received = 0
                        limit = (
                            AudioTools.MAX_BYTES + 1024 * 1024 - 65536
                            if request.url.path.startswith("/api/audio/tools/")
                            else service.MAX_AUDIO_SOURCE_BYTES
                            if request.url.path == "/api/audio/source"
                            else service.segmented_head_swap.MAX_BYTES
                            if request.url.path
                            in {"/api/video-head-swaps/source", "/api/video/clip"}
                            else AudioReference.MAX_BYTES
                        ) + 65536

                        async def limited_receive():
                            nonlocal received, upload_too_large
                            message = await receive()
                            if message["type"] == "http.request":
                                received += len(message.get("body", b""))
                                if received > limit:
                                    upload_too_large = True
                                    # 让 multipart parser 按其原生异常路径关闭已落盘临时文件。
                                    raise MultiPartException("上传或请求内容过大")
                            return message

                        request._receive = limited_receive
                    else:
                        limit = (
                            config.max_bytes + 65536
                            if request.url.path in {"/api/files", "/api/assets/video"}
                            else 300 * 1024
                            if request.url.path in {"/api/long-videos", "/api/prompts/optimize"}
                            else 65536
                        )
                        body = bytearray()
                        async for chunk in request.stream():
                            body.extend(chunk)
                            if len(body) > limit:
                                return JSONResponse(
                                    {"detail": "上传或请求内容过大"}, status_code=413
                                )
                        request._body = bytes(body)
            return await call_next(request)

        purpose = request.headers.get("x-minimax-origin", "user")
        if purpose not in {"user", "development"}:
            return JSONResponse({"detail": "任务用途无效"}, status_code=422)
        with service.origins.using(purpose):
            result = await response()
        if upload_too_large:
            result = JSONResponse({"detail": "上传或请求内容过大"}, status_code=413)
        result.headers["Cache-Control"] = "no-store"
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["Referrer-Policy"] = "no-referrer"
        result.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        )
        return result

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": str(exc.args[0])}, status_code=404)

    @app.get("/api/session")
    def session(request: Request):
        csrf = service.session(request.cookies.get("mobile_session"))
        return {"authenticated": bool(csrf), "csrf_token": csrf}

    @app.post("/api/login")
    def login(body: LoginRequest, request: Request):
        address = request.client.host if request.client else "unknown"
        now = config.monotonic()
        with service.lock:
            recent = [stamp for stamp in attempts.get(address, []) if now - stamp < 60]
            attempts[address] = recent
            if len(recent) >= 10:
                return JSONResponse({"detail": "尝试过多，请一分钟后再试"}, status_code=429)
            if not config.password or not hmac.compare_digest(
                body.password.encode(), config.password.encode()
            ):
                recent.append(now)
                return JSONResponse({"detail": "访问口令不正确"}, status_code=401)
            attempts.pop(address, None)
            service.logout(request.cookies.get("mobile_session"))
            token, csrf = service.new_session()
        return authenticated_response(request, token, csrf)

    def authenticated_response(request, token, csrf):
        response = JSONResponse({"authenticated": True, "csrf_token": csrf})
        response.set_cookie(
            "mobile_session",
            token,
            max_age=30 * 86400,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
        )
        return response

    @app.post("/api/password")
    def change_password(body: LoginRequest, request: Request):
        token, csrf = service.change_password(body.password)
        return authenticated_response(request, token, csrf)

    @app.post("/api/logout")
    def logout(request: Request):
        service.logout(request.cookies.get("mobile_session"))
        response = JSONResponse({"authenticated": False, "csrf_token": None})
        response.delete_cookie("mobile_session")
        return response

    @app.get("/api/health")
    def health():
        if service.remote is not None:
            try:
                data = service.remote.health()
                return {
                    "comfy_available": bool(data.get("comfy_available")),
                    "message": data.get("message") or "算力节点已连接",
                    "mode": "remote",
                    "agent_label": data.get("label") or service.remote.label,
                    "realtime_available": False,
                }
            except (ValueError, OSError):
                return {
                    "comfy_available": False,
                    "message": f"暂时连不上 {service.remote.label}，离线工具与历史仍可用",
                    "mode": "remote",
                    "agent_label": service.remote.label,
                    "realtime_available": False,
                }
            except Exception:
                return {
                    "comfy_available": False,
                    "message": f"暂时连不上 {service.remote.label}，请稍后重试",
                    "mode": "remote",
                    "agent_label": service.remote.label,
                    "realtime_available": False,
                }
        try:
            service.gateway.request("GET", "/system_stats")
            return {
                "comfy_available": True,
                "message": "生成服务已连接",
                "mode": "local",
                "agent_label": None,
                "realtime_available": True,
            }
        except (ValueError, OSError):
            return {
                "comfy_available": False,
                "message": "暂时连不上 ComfyUI，请确认已启动",
                "mode": "local",
                "agent_label": None,
                "realtime_available": True,
            }
        except Exception:
            return {
                "comfy_available": False,
                "message": "暂时连不上 ComfyUI，请稍后重试",
                "mode": "local",
                "agent_label": None,
                "realtime_available": True,
            }

    def public_job(job):
        result = {key: value for key, value in job.items() if key != "graph"}
        progress = service.progress.snapshot(job)
        if progress is not None:
            result["progress"] = progress
        return result

    @app.get("/api/jobs")
    def jobs(
        page: int = Query(1, ge=1),
        page_size: int = Query(12, ge=1, le=100),
        snapshot: int | None = Query(None, ge=0, le=2**63 - 1),
        workflow: str | None = Query(None, min_length=1, max_length=32),
        origin: Literal["user", "development", "all"] = "user",
    ):
        if workflow is not None and workflow not in service.WORKFLOWS | {"image_generation"}:
            raise HTTPException(status_code=422, detail="不支持的任务类型")
        result = service.jobs_page(page, page_size, snapshot, workflow=workflow, origin=origin)
        result["jobs"] = [public_job(job) for job in result["jobs"]]
        return result

    @app.get("/api/jobs/active")
    def active_jobs(origin: Literal["user", "development", "all"] = "user"):
        return {
            "jobs": [
                public_job(job)
                for job in service.active_jobs(
                    visible_only=True, origin=origin, include_waiting=True
                )
            ]
        }

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = service.get_job(job_id)
        if job["hidden"]:
            raise KeyError("任务已删除")
        return public_job(job)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_waiting(job_id: str):
        return public_job(service.task_queue.cancel(job_id))

    @app.post("/api/jobs/delete")
    def delete_jobs(body: DeleteRequest):
        return service.delete_jobs(body.ids)

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: str):
        return service.delete_jobs([job_id])["results"][0]

    @app.post("/api/origins")
    def change_origins(body: OriginChangeRequest):
        return service.origins.change(body.kind, body.ids, body.origin)

    @app.post("/api/assets/delete")
    def delete_assets(body: DeleteRequest):
        return service.delete_assets(body.ids)

    @app.get("/api/assets")
    def assets(
        page: int = Query(1, ge=1),
        page_size: int = Query(24, ge=1, le=100),
        query: str = Query("", max_length=255),
        media_type: Literal["image", "video", "audio"] | None = None,
        source: Literal["input", "output"] | None = None,
        origin: Literal["user", "development", "all"] = "user",
    ):
        return service.assets_page(page, page_size, query, media_type, source, origin)

    @app.get("/api/audio/models")
    def audio_models():
        if service.remote is not None:
            try:
                return {"models": service.remote.capabilities()["audio"]}
            except Exception:
                return {"models": []}
        from minimax.audio_workflow import audio_models as available_models

        return {"models": available_models(config.repo_root)}

    @app.post("/api/jobs")
    def submit(body: JobRequest):
        return public_job(service.submit(body.model_dump()))

    @app.post("/api/long-videos")
    def submit_long_video(body: JobRequest):
        if body.workflow != "long_video":
            raise ValueError("此入口只接受分段长视频")
        return public_job(service.submit(body.model_dump()))

    @app.post("/api/long-videos/{job_id}/action")
    def long_video_action(job_id: str, body: LongVideoAction):
        return public_job(service.long_video.action(job_id, body.action, body.index))

    @app.post("/api/video-head-swaps/source")
    def upload_head_swap_source(file: UploadFile):
        from minimax.audio_source_routes import SourceTooLargeError

        try:
            return service.segmented_head_swap.upload(file.file, file.filename)
        except SourceTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            file.file.close()

    @app.post("/api/video-head-swaps/{job_id}/action")
    def head_swap_action(job_id: str, body: HeadSwapAction):
        return public_job(service.segmented_head_swap.action(job_id, body.action))

    @app.post("/api/video-motion-transfers/{job_id}/action")
    def motion_transfer_action(job_id: str, body: HeadSwapAction):
        return public_job(service.segmented_motion_transfer.action(job_id, body.action))

    @app.post("/api/assets/video")
    def upload_video_asset(file: UploadFile):
        try:
            return service.upload_video_asset(file.file.read(config.max_bytes + 1), file.filename)
        finally:
            file.file.close()

    @app.post("/api/files")
    def upload(file: UploadFile):
        try:
            return service.upload(file.file.read(config.max_bytes + 1), file.filename)
        finally:
            file.file.close()

    @app.get("/api/files")
    def unused_uploads(origin: Literal["user", "development", "all"] = "user"):
        return {"files": service.unused_uploads(origin=origin)}

    @app.get("/api/files/{file_id}")
    def file(file_id: str, download: bool = False):
        path = service.file_path(file_id)
        return FileResponse(
            path,
            media_type={
                ".mp4": "video/mp4",
                ".wav": "audio/wav",
                ".flac": "audio/flac",
                ".mp3": "audio/mpeg",
            }.get(path.suffix, "image/png"),
            filename=service._file(file_id)["name"],
            content_disposition_type="attachment" if download else "inline",
        )

    @app.post("/api/files/{file_id}/transcript")
    def transcript(file_id: str):
        return service.transcript(file_id)

    @app.post("/api/files/{file_id}/reuse")
    def reuse(file_id: str, media_type: Literal["image", "video", "audio"] = "image"):
        return service.reuse(file_id, media_type=media_type)

    @app.post("/api/files/{file_id}/delete")
    def delete_upload(file_id: str):
        return service.delete_upload(file_id)

    @app.delete("/api/jobs/{job_id}/files")
    def delete_job_files(job_id: str):
        return service.delete_job_files(job_id)

    frontend = config.frontend_dir or config.repo_root / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    else:

        @app.get("/")
        def not_built():
            return JSONResponse({"detail": "请先构建 frontend，再启动手机入口"}, status_code=503)

    return app
