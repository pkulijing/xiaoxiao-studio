"""Authenticated streamed upload entry for long voice-conversion sources."""

from fastapi import FastAPI, HTTPException, UploadFile


class SourceTooLargeError(ValueError):
    """The source exceeds its dedicated byte budget."""


def register_audio_source_routes(app: FastAPI, service) -> None:
    @app.post("/api/audio/source")
    def source(file: UploadFile):
        try:
            return service.upload_audio_source(file.file, file.filename)
        except SourceTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            file.file.close()
