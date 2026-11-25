"""认证WebSocket；录音持久提交后确认，按序重传去重。"""

import asyncio
import hmac
import json
import sqlite3
import struct
from contextlib import suppress
from itertools import chain
from urllib.parse import urlsplit

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from starlette.responses import JSONResponse, StreamingResponse

from minimax.avatar_chat import AvatarChat


def register_voice_call_routes(app, service):
    @app.get("/api/voice-calls/{job_id}/diagnostics")
    def diagnostics(job_id: str, turn_id: str | None = None, download: bool = False):
        try:
            result = service.voice_diagnostics.read(job_id, turn_id)
        except KeyError as exc:
            raise HTTPException(404, "通话不存在或已删除") from exc
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "调用诊断存储暂不可用，请稍后重试") from exc
        headers = {"Cache-Control": "no-store"}
        if download:
            headers["Content-Disposition"] = 'attachment; filename="voice-diagnostics.json"'
        return JSONResponse(result, headers=headers)

    @app.post("/api/voice-calls/{job_id}/end")
    async def end_voice_call(job_id: str):
        return await asyncio.to_thread(service.voice_calls.end_session, job_id)

    @app.get("/api/voice-calls/{job_id}/recording.wav")
    def recording(job_id: str):
        job = service.get_job(job_id)
        if job["workflow"] != "voice_chat" or job["hidden"] or job["status"] == "deleted":
            raise HTTPException(404, "录音不存在或已删除")
        journal = service.voice_calls.journal
        upto, size = journal.snapshot(job_id)
        if not size:
            raise HTTPException(404, "尚无已保存录音")
        header = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            size + 36,
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            size,
        )
        return StreamingResponse(
            chain([header], journal.audio(job_id, upto=upto)),
            media_type="audio/wav",
            headers={
                "Content-Disposition": 'attachment; filename="recording.wav"',
                "Content-Length": str(size + 44),
            },
        )

    @app.websocket("/api/voice-calls/ws")
    async def voice_socket(socket: WebSocket):
        token = socket.cookies.get("mobile_session")
        csrf = service.session(token)
        origin = urlsplit(socket.headers.get("origin", ""))
        if (
            not csrf
            or origin.scheme not in {"http", "https"}
            or origin.netloc != socket.headers.get("host")
        ):
            await socket.close(code=1008)
            return
        await socket.accept()
        call = lease = sender = None

        async def send(event):
            await asyncio.wait_for(socket.send_json(event), timeout=3)

        try:
            message = await asyncio.wait_for(socket.receive(), timeout=10)
            raw = message.get("text", "")
            if not raw or len(raw.encode()) > 16384:
                raise ValueError("通话配置过大或格式无效")
            payload = json.loads(raw)
            if (
                not isinstance(payload, dict)
                or not isinstance(payload.get("type"), str)
                or payload.get("type") not in {"start", "resume"}
                or not isinstance(payload.get("csrf"), str)
                or not hmac.compare_digest(payload["csrf"].encode(), csrf.encode())
                or service.session(token) != csrf
            ):
                raise ValueError("请刷新页面后重新开始通话")
            if payload.get("audio_protocol") != 2:
                raise ValueError("语音传输协议已升级，请刷新页面后继续通话")
            stream = AvatarChat.identifier(payload.get("audio_stream"))
            if payload["type"] == "start":
                try:
                    existing = service.get_job(payload.get("id"))
                except KeyError:
                    pass
                else:
                    if (
                        existing.get("audio_stream") == stream
                        and existing.get("workflow") == "voice_chat"
                    ):
                        payload["type"] = "resume"
            with service.origins.using(payload.get("origin", "user")):
                call, lease = await asyncio.to_thread(service.voice_calls.connect, payload)
            state = await asyncio.to_thread(call.configure_audio, stream, lease=lease)
            await send({"type": "input_state", "stream": stream, **state})

            async def deliver():
                while True:
                    try:
                        events = await asyncio.to_thread(call.read_events, lease)
                    except InterruptedError:
                        await send(
                            {
                                "type": "error",
                                "message": "通话已被另一页面接管，本页录音已保留，请使用新页面",
                                "fatal": True,
                            }
                        )
                        await socket.close(code=1000)
                        return
                    for event in events:
                        await send(event)
                    if not call.thread.is_alive() and call.events.empty():
                        await socket.close(code=1000)
                        return
                    await asyncio.sleep(0.02)

            sender = asyncio.create_task(deliver())
            authenticated_at = service.config.monotonic()
            controls = 0
            while not sender.done():
                try:
                    message = await asyncio.wait_for(socket.receive(), timeout=0.5)
                except TimeoutError:
                    message = {}
                now = service.config.monotonic()
                if now - authenticated_at >= 1:
                    if not service.session(token):
                        raise ValueError("登录已失效，请重新登录")
                    authenticated_at, controls = now, 0
                if message.get("type") == "websocket.disconnect":
                    return
                if message.get("bytes") is not None:
                    data = message["bytes"]
                    if len(data) < 12 or len(data) > 2572 or data[:4] != b"VC02":
                        raise ValueError("音频须为有界PCM16序号块，请刷新页面")
                    sequence, flags = struct.unpack(">II", data[4:12])
                    while not await asyncio.to_thread(call.can_accept_audio):
                        await asyncio.to_thread(call.alive)
                        if sender.done():
                            await sender
                            return
                        await asyncio.sleep(0.05)
                    ack = await asyncio.to_thread(
                        call.accept_audio, stream, sequence, data[12:], flags, lease=lease
                    )
                    # 所有下行状态均使用同一FIFO，避免提示与旧状态交错。
                    await asyncio.to_thread(call.push, ack)
                elif message.get("text") is not None:
                    controls += 1
                    if controls > 100 or len(message["text"].encode()) > 8192:
                        raise ValueError("通话控制消息过多或过大")
                    value = json.loads(message["text"])
                    if not isinstance(value, dict):
                        raise ValueError("通话操作格式无效")
                    await asyncio.to_thread(call.control, value, lease=lease)
                    if value.get("type") in {"end", "detach"}:
                        return
            await sender
        except (
            ValueError,
            KeyError,
            InterruptedError,
            TimeoutError,
            OSError,
            sqlite3.Error,
        ) as exc:
            if call:
                await asyncio.to_thread(call.end, lease=lease)
            error = (
                "录音保存失败，未确认内容仍保留在浏览器，请稍后继续"
                if isinstance(exc, (OSError, sqlite3.Error))
                else str(exc)[:500]
            )
            with suppress(RuntimeError, WebSocketDisconnect, TimeoutError):
                await send({"type": "error", "message": error, "fatal": True})
                await socket.close(code=1008)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if sender:
                sender.cancel()
                with suppress(
                    asyncio.CancelledError, RuntimeError, WebSocketDisconnect, TimeoutError
                ):
                    await sender
            if call:
                await asyncio.to_thread(call.detach, lease)
                if call.stop.is_set():
                    await asyncio.to_thread(call.runner.close)
                    await asyncio.to_thread(call.wait)
