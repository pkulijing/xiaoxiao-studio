"""浏览器评审身份、独立评分与不暴露模型映射的试听接口。"""

import hashlib
import json
import re
import secrets
from collections import defaultdict
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import Body, Request, Response
from fastapi.responses import FileResponse

from minimax.music_comparison import merge_music_rating
from minimax.music_workflow import MUSIC_MODELS

COOKIE = "music_reviewer"
GUEST_COOKIE = "music_review_invite"


class MusicReviews:
    def __init__(self, service, comparison):
        self.service, self.comparison = service, comparison
        with service.lock:
            service.db.executescript("""
                CREATE TABLE IF NOT EXISTS music_reviewers (
                    id TEXT PRIMARY KEY, secret_hash TEXT UNIQUE NOT NULL,
                    nickname TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS music_reviews (
                    reviewer TEXT NOT NULL, job TEXT NOT NULL, scores TEXT NOT NULL,
                    PRIMARY KEY(reviewer, job));
                CREATE TABLE IF NOT EXISTS music_review_invites (
                    id TEXT PRIMARY KEY, case_id TEXT NOT NULL,
                    token_hash TEXT UNIQUE NOT NULL, csrf TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1);
            """)

    @staticmethod
    def allowed_guest(method, path):
        return (
            (method == "GET" and path == "/api/music/comparison/blind")
            or (method == "POST" and path == "/api/music/comparison/reviewer")
            or (
                method == "PUT"
                and re.fullmatch(r"/api/music/comparison/blind/[^/]+/rating", path) is not None
            )
            or (
                method in {"GET", "HEAD"}
                and re.fullmatch(r"/api/music/comparison/blind/files/[^/]+", path) is not None
            )
        )

    def guest_session(self, token):
        if not isinstance(token, str) or not 1 <= len(token) <= 128:
            return None
        try:
            case = self.comparison.case()["id"]
        except (ValueError, KeyError):
            return None
        with self.service.lock:
            row = self.service.db.execute(
                "SELECT csrf FROM music_review_invites WHERE token_hash=? AND case_id=? AND enabled=1",
                (hashlib.sha256(token.encode()).hexdigest(), case),
            ).fetchone()
            return row["csrf"] if row else None

    def invite(self):
        with self.service.lock:
            status = self.comparison.status()
            if not status["available"] or not status["jobs"]:
                raise ValueError("还没有可邀请盲评的样本")
            identifier, token, csrf = (
                str(uuid4()),
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
            )
            self.service.db.execute(
                "INSERT INTO music_review_invites VALUES(?,?,?,?,1)",
                (
                    identifier,
                    status["case"]["id"],
                    hashlib.sha256(token.encode()).hexdigest(),
                    csrf,
                ),
            )
            self.service.db.commit()
            return {"id": identifier, "token": token}

    def revoke(self, identifier):
        with self.service.lock:
            if not self.service.db.execute(
                "UPDATE music_review_invites SET enabled=0 WHERE id=?", (identifier,)
            ).rowcount:
                raise KeyError("找不到邀请")
            self.service.db.commit()
        return {"revoked": True}

    def current(self, token):
        if not isinstance(token, str) or not 1 <= len(token) <= 128:
            return None
        with self.service.lock:
            row = self.service.db.execute(
                "SELECT id,nickname FROM music_reviewers WHERE secret_hash=?",
                (hashlib.sha256(token.encode()).hexdigest(),),
            ).fetchone()
            return dict(row) if row else None

    def start(self, body, token):
        name = body.get("nickname")
        if (
            set(body) != {"nickname"}
            or not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 40
        ):
            raise ValueError("请填写1到40字的评审昵称")
        with self.service.lock:
            profile = self.current(token)
            if profile:
                self.service.db.execute(
                    "UPDATE music_reviewers SET nickname=? WHERE id=?",
                    (name.strip(), profile["id"]),
                )
                profile["nickname"] = name.strip()
            else:
                token = secrets.token_urlsafe(32)
                profile = {"id": str(uuid4()), "nickname": name.strip()}
                self.service.db.execute(
                    "INSERT INTO music_reviewers VALUES(?,?,?)",
                    (
                        profile["id"],
                        hashlib.sha256(token.encode()).hexdigest(),
                        profile["nickname"],
                    ),
                )
            self.service.db.commit()
            return profile, token

    def blind(self, token):
        with self.service.lock:
            status = self.comparison.status()
            if not status["available"]:
                return {
                    "available": False,
                    "reason": status["reason"],
                    "samples": [],
                    "reviewer": None,
                }
            profile = self.current(token)
            scores = {}
            if profile:
                scores = {
                    row["job"]: json.loads(row["scores"])
                    for row in self.service.db.execute(
                        "SELECT job,scores FROM music_reviews WHERE reviewer=?", (profile["id"],)
                    )
                }
            samples = []
            for job in sorted(status["jobs"], key=lambda j: j["id"]):
                live = {item["id"] for item in job["outputs"] if not item["deleted"]}
                analysis = job.get("music_analysis", {})
                original = next(
                    (item for item in job["outputs"] if item["id"] == job.get("music_source_id")),
                    {},
                )

                def url(identifier, live=live):
                    return (
                        f"/api/music/comparison/blind/files/{identifier}"
                        if identifier in live
                        else None
                    )

                samples.append(
                    {
                        "id": job["id"],
                        "label": f"样本 {job['id'][:6]}",
                        "status": job["status"],
                        "original_url": url(job.get("music_source_id")),
                        "matched_url": url(analysis.get("matched_id")),
                        "duration": analysis.get("duration", original.get("duration")),
                        "gain_db": analysis.get("gain_db"),
                        "music_rating": scores.get(job["id"], {}),
                    }
                )
            reference = (
                status["case"].get("reference_matched_file") or status["case"]["reference_file"]
            )
            return {
                "available": True,
                "reviewer": profile,
                "samples": samples,
                "reference_url": f"/api/music/comparison/blind/files/{reference['id']}",
            }

    def rate(self, token, identifier, scores):
        with self.service.lock:
            profile = self.current(token)
            if not profile:
                raise ValueError("请先填写评审昵称")
            job = self.service.get_job(identifier)
            if (
                job.get("hidden")
                or job.get("comparison_case") != self.comparison.case()["id"]
                or job["status"] != "completed"
            ):
                raise ValueError("任务不属于可评分的对比样本")
            old = self.service.db.execute(
                "SELECT scores FROM music_reviews WHERE reviewer=? AND job=?",
                (profile["id"], identifier),
            ).fetchone()
            updated = merge_music_rating(json.loads(old["scores"]) if old else {}, scores)
            self.service.db.execute(
                "INSERT INTO music_reviews VALUES(?,?,?) ON CONFLICT(reviewer,job) DO UPDATE SET scores=excluded.scores",
                (profile["id"], identifier, json.dumps(updated)),
            )
            self.service.db.commit()
            return updated

    def file(self, identifier, download):
        with self.service.lock:
            status = self.comparison.status()
            if not status["available"]:
                raise KeyError("对比案例尚未准备")
            allowed = {}
            for key in ("reference_file", "reference_matched_file"):
                if item := status["case"].get(key):
                    allowed[item["id"]] = "reference"
            for job in status["jobs"]:
                for kind, file_id in (
                    ("original", job.get("music_source_id")),
                    ("matched", job.get("music_analysis", {}).get("matched_id")),
                ):
                    if any(
                        item["id"] == file_id and not item["deleted"] for item in job["outputs"]
                    ):
                        allowed[file_id] = f"sample-{job['id'][:6]}-{kind}"
            if identifier not in allowed:
                raise KeyError("找不到盲评音频")
            path = self.service.file_path(identifier)
            filename = allowed[identifier] + Path(path).suffix
        return FileResponse(
            path,
            media_type="audio/mpeg" if path.suffix == ".mp3" else "audio/wav",
            filename=filename,
            content_disposition_type="attachment" if download else "inline",
        )

    def summary(self):
        with self.service.lock:
            jobs = self.comparison.jobs()
            mapping = {job["id"]: job for job in jobs}
            baseline = {job["id"]: job["music_rating"] for job in jobs if job.get("music_rating")}
            reviewers = [{"id": "baseline", "nickname": "原评审", "scores": baseline}]
            for row in self.service.db.execute(
                "SELECT id,nickname FROM music_reviewers ORDER BY rowid"
            ):
                scores = {
                    r["job"]: json.loads(r["scores"])
                    for r in self.service.db.execute(
                        "SELECT job,scores FROM music_reviews WHERE reviewer=?", (row["id"],)
                    )
                    if r["job"] in mapping
                }
                reviewers.append({**dict(row), "scores": scores})

            def aggregate(rows):
                groups = defaultdict(list)
                for ratings in rows:
                    for identifier, values in ratings.items():
                        groups[mapping[identifier].get("music_engine", "ace")].append(values)
                result = []
                for engine, values in groups.items():
                    means = {}
                    for key in ("clarity", "bass", "treble", "separation", "melody", "overall"):
                        numbers = [score[key] for score in values if key in score]
                        means[key] = sum(numbers) / len(numbers) if numbers else None
                    result.append(
                        {
                            "engine": engine,
                            "label": MUSIC_MODELS[engine]["label"],
                            "count": len(values),
                            "means": means,
                        }
                    )
                return result

            return {
                "reviewers": [
                    {
                        "id": r["id"],
                        "nickname": r["nickname"],
                        "count": len(r["scores"]),
                        "models": aggregate([r["scores"]]),
                    }
                    for r in reviewers
                ],
                "models": aggregate([r["scores"] for r in reviewers]),
                "invites": [
                    dict(row)
                    for row in self.service.db.execute(
                        "SELECT id,enabled FROM music_review_invites WHERE case_id=? ORDER BY rowid DESC",
                        (self.comparison.case()["id"],),
                    )
                ],
            }


def register_music_reviews_routes(app, service, comparison):
    reviews = MusicReviews(service, comparison)
    service.music_reviews = reviews

    @app.get("/api/music/comparison/blind/session")
    def blind_session(request: Request):
        normal = service.session(request.cookies.get("mobile_session"))
        csrf = normal or reviews.guest_session(request.cookies.get(GUEST_COOKIE))
        return {
            "authenticated": bool(csrf),
            "csrf_token": csrf,
            "guest": bool(csrf) and not bool(normal),
        }

    @app.post("/api/music/comparison/invite-login")
    def invite_login(request: Request, response: Response, body: Annotated[dict, Body()]):
        if set(body) != {"token"} or not reviews.guest_session(body.get("token")):
            raise ValueError("邀请链接无效或已停用，请向邀请人索取新链接")
        response.set_cookie(
            GUEST_COOKIE,
            body["token"],
            path="/api/music/comparison",
            max_age=30 * 24 * 3600,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )
        normal = service.session(request.cookies.get("mobile_session"))
        csrf = normal or reviews.guest_session(body["token"])
        return {"authenticated": True, "csrf_token": csrf, "guest": not bool(normal)}

    @app.post("/api/music/comparison/invites")
    def invite():
        return reviews.invite()

    @app.delete("/api/music/comparison/invites/{identifier}")
    def revoke(identifier: str):
        return reviews.revoke(identifier)

    @app.get("/api/music/comparison/blind")
    def blind(request: Request):
        return reviews.blind(request.cookies.get(COOKIE))

    @app.post("/api/music/comparison/reviewer")
    def reviewer(request: Request, response: Response, body: Annotated[dict, Body()]):
        profile, token = reviews.start(body, request.cookies.get(COOKIE))
        response.set_cookie(
            COOKIE,
            token,
            max_age=365 * 24 * 3600,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )
        return profile

    @app.put("/api/music/comparison/blind/{identifier}/rating")
    def rating(identifier: str, request: Request, scores: Annotated[dict, Body()]):
        return reviews.rate(request.cookies.get(COOKIE), identifier, scores)

    @app.get("/api/music/comparison/blind/files/{identifier}")
    def file(identifier: str, download: bool = False):
        return reviews.file(identifier, download)

    @app.get("/api/music/comparison/reviews")
    def summary():
        return reviews.summary()
