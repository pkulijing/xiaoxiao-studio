"""Authenticated app route for local reference-audio extraction."""

from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from minimax.audio_reference import AudioReference, ReferenceTooLargeError


def register_audio_reference_routes(app: FastAPI, service) -> None:
    @app.post("/api/audio/reference")
    def reference(
        file: Annotated[UploadFile, File()],
        start: Annotated[float, Form()] = 0,
        end: Annotated[float, Form()] = 12,
    ):
        try:
            return AudioReference.create(service, file.file, file.filename, start, end)
        except ReferenceTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            file.file.close()
