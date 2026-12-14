"""离线编解码音频工具的 multipart 入口，沿用主站登录与 CSRF。"""

import asyncio
import threading
from functools import partial

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile

from minimax.audio_source_routes import SourceTooLargeError
from minimax.audio_tools import AudioTools, AudioToolsCancelled


async def _execute(request, operation):
    # 每次请求单独持有取消信号；等待线程完成后才允许 UploadFile 被关闭。
    cancel_event = threading.Event()
    worker = asyncio.create_task(asyncio.to_thread(operation, cancel_event=cancel_event))
    try:
        while not worker.done():
            if await request.is_disconnected():
                cancel_event.set()
            await asyncio.wait({worker}, timeout=0.05)
        return await worker
    except asyncio.CancelledError:
        cancel_event.set()
        # shield 防止 ASGI 任务取消同时取消 Future，底层线程仍须收尾。
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                # 原始 ASGI 取消优先；线程失败也已经完成资源清理。
                break
        if not worker.cancelled():
            worker.exception()
        raise
    except AudioToolsCancelled as exc:
        raise HTTPException(status_code=499, detail=str(exc)) from exc
    except SourceTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def register_audio_tools_routes(app: FastAPI, service) -> None:
    tools = AudioTools(service)

    @app.post("/api/audio/tools/convert")
    async def convert(request: Request, file: UploadFile):
        try:
            return await _execute(request, partial(tools.convert, file.file, file.filename))
        finally:
            file.file.close()

    @app.post("/api/audio/tools/merge")
    async def merge(request: Request, files: list[UploadFile], output_format: str = Form("mp3")):
        try:
            return await _execute(
                request,
                partial(tools.merge, [(file.file, file.filename) for file in files], output_format),
            )
        finally:
            for file in files:
                file.file.close()
