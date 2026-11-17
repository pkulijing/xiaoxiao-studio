"""公开共同输入的溯源、线性响度匹配及受现有素材权限保护的对比。"""

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
from html.parser import HTMLParser
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import Body
from PIL import Image


class _CaseParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell, self.summary = [], None, -1, False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row, self.cell = {"cells": [], "sources": []}, -1
        if tag == "summary":
            self.summary = True
        if self.row is None:
            return
        if tag == "td":
            self.row["cells"].append("")
            self.cell += 1
        if tag == "br" and self.cell >= 0:
            self.row["cells"][self.cell] += "\n"
        if tag == "source":
            self.row["sources"].append(dict(attrs).get("src", ""))

    def handle_data(self, text):
        if self.row is not None and self.cell >= 0 and not self.summary:
            self.row["cells"][self.cell] += text

    def handle_endtag(self, tag):
        if tag == "summary":
            self.summary = False
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def parse_public_case(html, identifier="13"):
    parser = _CaseParser()
    parser.feed(html)
    source = f"static/audios/suno45/chinese/{identifier}.mp3"
    matches = [row for row in parser.rows if source in row["sources"]]
    if len(matches) != 1 or len(matches[0]["cells"]) < 2:
        raise ValueError("无法唯一核实公开中文案例与Suno音频的映射")
    cells = matches[0]["cells"]
    prompt = cells[0].strip()
    lyrics = "\n".join(line.strip() for line in cells[1].splitlines() if line.strip())
    if not prompt or not re.match(r"\[(Intro|Verse)\]", lyrics):
        raise ValueError("公开案例风格或完整歌词结构缺失")
    return {
        "id": f"heartmula-zh{identifier}",
        "label": f"中文原声 · 公开案例{identifier}",
        "prompt": prompt,
        "lyrics": lyrics,
        "source_page": "https://heartmula.github.io/",
        "source_audio": "https://heartmula.github.io/" + source,
        "suno_version": "v4.5",
        "lyrics_sha256": hashlib.sha256(lyrics.encode()).hexdigest(),
        "source_page_sha256": hashlib.sha256(html.encode()).hexdigest(),
        "unknown": ["Suno内部提示与改写", "高级设置", "参考音频及编辑历史", "样本筛选过程"],
        "seeds": [43, 44, 45],
    }


def safe_gain(loudness, peak, *, target=-18.0):
    if not all(math.isfinite(value) for value in (loudness, peak, target)):
        raise ValueError("音频响度不可测，不能匹配静音或无效音频")
    return min(target - loudness, -1.5 - peak)


def probe(path):
    value = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "format=duration:stream=sample_rate,channels,codec_name",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    info = json.loads(value.stdout)
    audio = info["streams"][0]
    return {
        "duration": float(info["format"]["duration"]),
        "sample_rate": int(audio["sample_rate"]),
        "channels": audio["channels"],
        "codec": audio["codec_name"],
    }


def measure(path):
    value = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "loudnorm=I=-18:TP=-1.5:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    start, end = value.stderr.rfind("{"), value.stderr.rfind("}")
    stats = json.loads(value.stderr[start : end + 1])
    loudness, peak = float(stats["input_i"]), float(stats["input_tp"])
    return {
        **probe(path),
        "integrated_lufs": loudness,
        "true_peak_dbtp": peak,
        "loudness_range_lu": float(stats["input_lra"]),
        "gain_db": safe_gain(loudness, peak),
    }


class MusicComparison:
    def __init__(self, service):
        self.service = service
        self.root = service.config.data_dir / "music-comparison"
        self.lock = threading.Lock()

    def case(self):
        try:
            return json.loads((self.root / "case.json").read_text())
        except (OSError, ValueError) as error:
            raise ValueError("公开对比案例尚未准备") from error

    def validate(self, payload):
        if not payload.get("comparison_case"):
            return None
        case = self.case()
        if payload.get("workflow") != "music" or payload["comparison_case"] != case["id"]:
            raise ValueError("对比案例无效")
        for key in ("prompt", "lyrics"):
            if payload.get(key, "").strip() != case[key]:
                raise ValueError("对比输入已修改；请作为普通创作提交，避免误标相同输入")
        if (
            payload.get("music_mode", "song") != "song"
            or payload.get("music_seconds", 60) != case["music_seconds"]
            or payload.get("seed") not in case["seeds"]
        ):
            raise ValueError("对比时长、模式或seed与固定案例不符")
        self.service.file_path(case["reference_file"]["id"])
        return case["reference_file"]["id"]

    def jobs(self):
        case = self.case()
        with self.service.lock:
            rows = self.service.db.execute(
                "SELECT id FROM jobs WHERE hidden=0 AND json_extract(body,'$.comparison_case')=? ORDER BY rowid",
                (case["id"],),
            ).fetchall()
            jobs = [self.service.get_job(row["id"]) for row in rows]
        return [{key: value for key, value in job.items() if key != "graph"} for job in jobs]

    def status(self):
        try:
            case = self.case()
            self.service.file_path(case["reference_file"]["id"])
        except (ValueError, KeyError) as error:
            return {"available": False, "reason": str(error), "jobs": []}
        if case.get("reference_matched_file"):
            try:
                self.service.file_path(case["reference_matched_file"]["id"])
            except (ValueError, KeyError):
                case.pop("reference_matched_file")
        return {"available": True, "case": case, "jobs": self.jobs()}

    def analyze(self, job_id):
        with self.lock:
            service = self.service
            with service.lock:
                job = service.get_job(job_id)
                if job.get("hidden") or job.get("comparison_case") != self.case()["id"]:
                    raise ValueError("任务不属于公开对比案例")
                if job["status"] != "completed":
                    raise ValueError("生成完成后才能分析")
                original = next(
                    (
                        item
                        for item in job["outputs"]
                        if Path(service._file(item["id"])["path"]).name.startswith("result_")
                        and not item["deleted"]
                    ),
                    None,
                )
                if not original:
                    raise ValueError("原始音频已删除")
                source = service.file_path(original["id"])
                if job.get("music_analysis"):
                    try:
                        for identifier in (
                            job["music_analysis"]["matched_id"],
                            job["music_analysis"]["spectrum_id"],
                        ):
                            service.file_path(identifier)
                        return job["music_analysis"]
                    except (KeyError, ValueError):
                        pass  # 允许只删除试听副本后重新分析，原始音频仍须存在。
                # 在归属锁内制作快照，分析不占服务锁，也不依赖源文件之后仍存在。
                with tempfile.NamedTemporaryFile(
                    suffix=".wav", dir=service.config.data_dir, delete=False
                ) as stream:
                    snapshot = Path(stream.name)
                    with source.open("rb") as raw:
                        shutil.copyfileobj(raw, stream)
            generation = uuid4().hex
            matched = source.parent / f"matched-{generation}.wav"
            spectrum = source.parent / f"spectrum-{generation}.png"
            committed = False
            try:
                metrics = measure(snapshot)
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-n",
                        "-i",
                        str(snapshot),
                        "-af",
                        f"volume={metrics['gain_db']:.8f}dB",
                        "-c:a",
                        "pcm_s16le",
                        str(matched),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=180,
                )
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-n",
                        "-i",
                        str(snapshot),
                        "-lavfi",
                        "showspectrumpic=s=900x400:legend=1",
                        "-frames:v",
                        "1",
                        str(spectrum),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=180,
                )
                with Image.open(spectrum) as image:
                    spectrum_size = image.size
                with service.lock:
                    current = service.get_job(job_id)
                    service.file_path(original["id"])
                    if current.get("hidden") or current.get("delete_outputs_pending"):
                        raise ValueError("任务正在删除，未保存分析副本")
                    for path, media, size in (
                        (matched, "audio/wav", (0, 0)),
                        (spectrum, "image/png", spectrum_size),
                    ):
                        item = service._register(
                            "output",
                            f"{job_id}/{path.name}",
                            *size,
                            media,
                            metrics["duration"] if path == matched else None,
                            metrics["sample_rate"] if path == matched else None,
                            metrics["channels"] if path == matched else None,
                            origin=service.origins.job_origin(job_id),
                        )
                        service.db.execute(
                            "INSERT OR IGNORE INTO refs VALUES(?,?,?)",
                            (job_id, item["id"], "outputs"),
                        )
                        metrics["matched_id" if path == matched else "spectrum_id"] = item["id"]
                    metrics["source_id"] = original["id"]
                    current["music_analysis"] = metrics
                    service._save(current)
                    committed = True
                return metrics
            except (OSError, subprocess.SubprocessError) as error:
                raise ValueError("音频分析未完成，请检查原始文件是否已删除或重试") from error
            finally:
                snapshot.unlink(missing_ok=True)
                if not committed:
                    matched.unlink(missing_ok=True)
                    spectrum.unlink(missing_ok=True)

    def recover(self, job_id):
        with self.lock:
            service = self.service
            with service.lock:
                job = service.get_job(job_id)
                if job.get("hidden") or job.get("comparison_case") != self.case()["id"]:
                    raise ValueError("任务不属于公开对比案例")
                if job["status"] == "completed":
                    return {key: value for key, value in job.items() if key != "graph"}
                if job["status"] != "failed" or not str(job.get("error", "")).startswith(
                    "生成结果无法读取"
                ):
                    raise ValueError("只能重新校验已生成但格式校验失败的音频")
            record = service.gateway.request("GET", f"/history/{job_id}").get(job_id, {})
            status = record.get("status", {})
            if status.get("completed") is not True or status.get("status_str") == "error":
                raise ValueError("后端尚未成功完成，不能恢复任务")
            with service.lock:
                current = service.get_job(job_id)
                if current.get("hidden") or current["status"] != "failed":
                    raise ValueError("任务状态已变化，请刷新")
                service._collect_outputs(current, record)
                service.file_path(current.get("music_source_id", ""))
                current.setdefault("music_validation_history", []).append(current["error"])
                current.update(status="completed", error=None)
                service._save(current)
                return {key: value for key, value in current.items() if key != "graph"}


def merge_music_rating(previous, scores):
    required = {"clarity", "bass", "treble", "separation", "overall"}
    if not required <= set(scores) <= required | {"melody"} or any(
        type(v) is not int or not 1 <= v <= 5
        for key, v in scores.items()
        if key != "melody" or v is not None
    ):
        raise ValueError("请为原有五项填写1到5分；旋律喜爱度可留空或填写1到5分")
    updated = {**previous, **scores}
    if updated.get("melody") is None:
        updated.pop("melody", None)
    return updated


def register_music_comparison_routes(app, service):
    comparison = MusicComparison(service)
    service.music_comparison = comparison

    @app.get("/api/music/comparison")
    def status():
        return comparison.status()

    @app.post("/api/music/comparison/{job_id}/analyze")
    def analyze(job_id: str):
        return comparison.analyze(job_id)

    @app.post("/api/music/comparison/{job_id}/recover")
    def recover(job_id: str):
        return comparison.recover(job_id)

    @app.put("/api/music/comparison/{job_id}/rating")
    def rate(job_id: str, scores: Annotated[dict, Body()]):
        with service.lock:
            job = service.get_job(job_id)
            if (
                job.get("hidden")
                or job.get("comparison_case") != comparison.case()["id"]
                or job["status"] != "completed"
            ):
                raise ValueError("任务不属于对比案例")
            # 旧页面只提交原有五项时，不覆盖其他页面已补的旋律评分。
            updated = merge_music_rating(job.get("music_rating", {}), scores)
            job["music_rating"] = updated
            service._save(job)
        return updated

    from minimax.music_reviews import register_music_reviews_routes

    register_music_reviews_routes(app, service, comparison)
