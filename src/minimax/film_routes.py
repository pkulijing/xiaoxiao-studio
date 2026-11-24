"""本地短片样片的认证观看与固定产物下载入口。"""

from fastapi import HTTPException
from fastapi.responses import FileResponse


def register_film_routes(app, config):
    folder = config.data_dir / "productions" / "bipartisan"
    media_types = {
        "preview.mp4": "video/mp4",
        "master.mp4": "video/mp4",
        "subtitles.srt": "application/x-subrip",
        "manifest.json": "application/json",
        "poster.jpg": "image/jpeg",
    }

    @app.get("/api/films/bipartisan")
    def viewer():
        path = config.repo_root / "productions" / "bipartisan" / "viewer.html"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="样片页面尚未就绪")
        return FileResponse(path, media_type="text/html")

    @app.get("/api/films/bipartisan/{filename}")
    def media(filename: str, download: bool = False):
        if filename not in media_types or not (folder / filename).is_file():
            raise HTTPException(status_code=404, detail="样片文件尚未就绪")
        return FileResponse(
            folder / filename,
            media_type=media_types[filename],
            filename=filename,
            content_disposition_type="attachment" if download else "inline",
        )
