"""Authenticated streamed upload entry for long voice-conversion sources."""

from fastapi import FastAPI, Form, HTTPException, UploadFile


class SourceTooLargeError(ValueError):
    """The source exceeds its dedicated byte budget."""


def register_audio_source_routes(app: FastAPI, service) -> None:
    @app.post("/api/audio/source")
    def source(file: UploadFile, recording_limit: float | None = Form(None, ge=0.3, le=600)):
        try:
            return service.upload_audio_source(
                file.file, file.filename, recording_limit=recording_limit
            )
        except SourceTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            file.file.close()
