"""本地短片样片的认证观看与固定产物下载入口。"""

from fastapi import HTTPException
from fastapi.responses import FileResponse


def register_film_routes(app, config):
    films = {"bipartisan", "bipartisan-full", "bipartisan-v2"}
    media_types = {
        "preview.mp4": "video/mp4",
        "master.mp4": "video/mp4",
        "subtitles.srt": "application/x-subrip",
        "manifest.json": "application/json",
        "poster.jpg": "image/jpeg",
        "v2-preview.mp4": "video/mp4",
        "v2-final.mp4": "video/mp4",
        "v2-no-subs.mp4": "video/mp4",
        "timeline.json": "application/json",
        "sources.json": "application/json",
        "qa.json": "application/json",
    }

    @app.get("/api/films/{film}")
    def viewer(film: str):
        if film not in films:
            raise HTTPException(status_code=404, detail="未找到该短片")
        path = config.repo_root / "productions" / film / "viewer.html"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="样片页面尚未就绪")
        return FileResponse(path, media_type="text/html")

    @app.get("/api/films/{film}/{filename}")
    def media(film: str, filename: str, download: bool = False):
        if film not in films:
            raise HTTPException(status_code=404, detail="未找到该短片")
        folder = config.data_dir / "productions" / film
        if filename not in media_types or not (folder / filename).is_file():
            raise HTTPException(status_code=404, detail="样片文件尚未就绪")
        return FileResponse(
            folder / filename,
            media_type=media_types[filename],
            filename=filename,
            content_disposition_type="attachment" if download else "inline",
        )
