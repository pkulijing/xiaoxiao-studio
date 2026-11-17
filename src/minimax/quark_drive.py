"""官方夸克 CLI 适配与个人参考资料库。"""

import json
import os
import re
import selectors
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from uuid import uuid4


def share_url(value, passcode=""):
    parts = urlsplit(value.strip())
    if (
        parts.scheme != "https"
        or parts.netloc != "pan.quark.cn"
        or not re.fullmatch(r"/s/[A-Za-z0-9]+/?", parts.path)
    ):
        raise ValueError("请输入 https://pan.quark.cn/s/ 开头的夸克分享链接")
    code = passcode.strip() or parse_qs(parts.query).get("pwd", [""])[0]
    if code and not re.fullmatch(r"[A-Za-z0-9]{1,64}", code):
        raise ValueError("提取码只能包含字母和数字")
    return urlunsplit(
        (
            "https",
            "pan.quark.cn",
            parts.path.rstrip("/"),
            urlencode({"pwd": code}) if code else "",
            "",
        )
    )


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9_~][A-Za-z0-9_|.~\-]{0,511}", value
    ):
        raise ValueError("文件或目录标识无效")
    return value


def auth_url(text):
    for value in re.findall(r"https://[^\s<>\"\x1b]+", text):
        value = value.rstrip(")],。")
        parts = urlsplit(value)
        if parts.netloc == "pan.quark.cn" and parts.path == "/open/v1/oauth/agent":
            return value
    return None


def safe_path(root, value):
    root = root.resolve()
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    if not path.resolve().is_relative_to(root) or path.resolve() == root:
        raise ValueError("文件路径超出资料专用目录")
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError("资料路径不能包含符号链接")
        if part == root:
            break
    return path


class QuarkError(ValueError):
    def __init__(self, message, *, code=None, notice="", authorization_url=None):
        super().__init__(message)
        self.code = code
        self.notice = notice
        self.authorization_url = authorization_url


class QuarkCLI:
    COMMANDS = {"login", "get-user-info", "share-detail", "saveas", "browse", "download"}
    ENV_KEYS = {
        "PATH",
        "HOME",
        "TMPDIR",
        "TEMP",
        "LANG",
        "LC_ALL",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS",
    }

    def __init__(self, script=None, node="node"):
        self.script = Path(script) if script else None
        self.node = node

    @property
    def installed(self):
        return bool(self.script and self.script.is_file() and shutil.which(self.node))

    def run(self, args, cwd, cancel, *, timeout=60, progress=None):
        if cancel.is_set():
            raise QuarkError("操作已停止，未启动外部进程")
        if not args or args[0] not in self.COMMANDS:
            raise ValueError("不支持此夸克操作")
        if not self.installed:
            raise QuarkError("夸克 CLI 未安装，请按使用说明准备官方工具")
        records, pending, count, link = [], {}, 0, None
        started = time.monotonic()
        # stderr 只用于捕获官方授权链接，不持久化调试日志或凭据。
        process = subprocess.Popen(
            [self.node, str(self.script), *args],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            umask=0o077,
            # 网站使用本次 OAuth 已授权的 Codex 渠道及其配置；独立启动也保持一致。
            # 不把父进程中其他平台标识或项目 API 密钥传给第三方运行时。
            env={
                **{key: value for key, value in os.environ.items() if key in self.ENV_KEYS},
                "CODEX_ENV": "1",
            },
        )
        try:
            with selectors.DefaultSelector() as selector:
                for stream in (process.stdout, process.stderr):
                    selector.register(stream, selectors.EVENT_READ)
                    pending[stream] = b""
                while selector.get_map():
                    if cancel.is_set():
                        raise QuarkError("操作已停止；云端转存可能仍在处理，请核对后再操作")
                    if time.monotonic() - started > timeout:
                        raise QuarkError(
                            "操作超时；云端结果可能尚未确认，请核对后再操作", authorization_url=link
                        )
                    for key, _ in selector.select(0.1):
                        chunk = os.read(key.fileobj.fileno(), 65536)
                        count += len(chunk)
                        if count > 8 * 1024 * 1024:
                            raise QuarkError("夸克响应超过大小限制")
                        pending[key.fileobj] += chunk
                        while b"\n" in pending[key.fileobj] or (not chunk and pending[key.fileobj]):
                            line, _, tail = pending[key.fileobj].partition(b"\n")
                            pending[key.fileobj] = tail
                            text = line.decode("utf-8", errors="replace").strip()
                            if not text:
                                continue
                            if args[0] == "login":
                                candidate = auth_url(text)
                                if candidate:
                                    link = candidate
                                    if progress:
                                        progress({"authorization_url": link})
                            if key.fileobj is process.stderr:
                                continue
                            try:
                                item = json.loads(text)
                            except ValueError as exc:
                                raise QuarkError("夸克响应不是有效的 NDJSON") from exc
                            if not isinstance(item, dict):
                                raise QuarkError("夸克响应格式无效")
                            records.append(item)
                            if item.get("type") == "progress" and progress:
                                data = item.get("data", {})
                                if isinstance(data, dict) and isinstance(
                                    data.get("percent"), (float, int)
                                ):
                                    progress({"percent": max(0, min(100, data["percent"]))})
                        if not chunk:
                            selector.unregister(key.fileobj)
                remaining = max(0.1, timeout - (time.monotonic() - started))
                try:
                    exitcode = process.wait(timeout=remaining)
                except subprocess.TimeoutExpired as exc:
                    raise QuarkError("夸克进程退出超时") from exc
            results = [item for item in records if item.get("type") == "result"]
            if not results:
                raise QuarkError("夸克未返回最终业务结果", authorization_url=link)
            value = results[-1]
            notice = value.get("notice") or {}
            notice = notice.get("text", "") if isinstance(notice, dict) else ""
            notice = notice if isinstance(notice, str) else ""
            if value.get("code") != 0 or exitcode != 0:
                message = str(value.get("msg") or "夸克操作失败")
                if args[0] == "login":
                    link = auth_url(message) or link
                    message = (
                        "请打开官方授权链接，扫码后将授权码填入页面"
                        if link
                        else "授权未完成，请检查授权码或重新获取授权链接"
                    )
                raise QuarkError(
                    message[:2000], code=value.get("code"), notice=notice, authorization_url=link
                )
            if not isinstance(value.get("data"), dict):
                raise QuarkError("夸克结果缺少有效数据")
            value["artifacts"] = [
                item.get("data", {}).get("file_path")
                for item in records
                if item.get("type") == "artifact"
            ]
            return value
        finally:
            # 连同 CLI 打开的浏览器辅助进程一起回收；正常结束也不遗留进程组。
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            process.stdout.close()
            process.stderr.close()


def file_items(rows):
    if not isinstance(rows, list):
        raise QuarkError("夸克文件列表格式无效")
    items = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("filename"), str):
            raise QuarkError("夸克文件条目缺少名称")
        fid = identifier(row.get("fid"))
        is_dir = str(row.get("file_type")) == "0" or row.get("category") == 0
        size = row.get("size")
        items.append(
            {
                "fid": fid,
                "name": row["filename"],
                "is_dir": is_dir,
                "size": size if isinstance(size, int) and size >= 0 else None,
            }
        )
    return items


class QuarkLibrary:
    def __init__(self, root, cli):
        self.root, self.cli = Path(root).resolve(), cli
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.closed = False
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="quark")
        self.db = sqlite3.connect(self.root / "library.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        (self.root / "library.sqlite3").chmod(0o600)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, url TEXT UNIQUE, title TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        """)
        for row in self.db.execute("SELECT body FROM tasks").fetchall():
            task = json.loads(row[0])
            if task["status"] in {"queued", "running"}:
                task.update(status="unknown", message="网站已重启，结果待核对；请勿直接重复转存")
                self._store(task)
        self.db.commit()

    def _store(self, task):
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO tasks VALUES(?,?)",
                (task["id"], json.dumps(task, ensure_ascii=False)),
            )
            self.db.commit()

    def task(self, task_id):
        with self.lock:
            row = self.db.execute("SELECT body FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError("找不到资料任务")
            return json.loads(row[0])

    def snapshot(self):
        with self.lock:
            return {
                "installed": self.cli.installed,
                "tasks": [
                    json.loads(row[0])
                    for row in self.db.execute(
                        "SELECT body FROM tasks ORDER BY rowid DESC LIMIT 40"
                    )
                ],
                "sources": [
                    dict(row)
                    for row in self.db.execute("SELECT * FROM sources ORDER BY rowid DESC")
                ],
                "files": [
                    json.loads(row[0])
                    for row in self.db.execute("SELECT body FROM files ORDER BY rowid DESC")
                ],
            }

    def _source(self, source_id):
        with self.lock:
            row = self.db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        if row is None:
            raise ValueError("请先查看分享目录")
        return dict(row)

    def submit(
        self,
        kind,
        *,
        url="",
        passcode="",
        parent_fid="0",
        page=1,
        fids=None,
        source_id="",
        token="",
    ):
        if kind not in {"login", "account", "share", "save", "browse", "download"}:
            raise ValueError("不支持此资料操作")
        parent_fid = identifier(parent_fid)
        if type(page) is not int or not 1 <= page <= 100000:
            raise ValueError("页码无效")
        fids = list(dict.fromkeys(identifier(fid) for fid in (fids or [])))
        if kind in {"save", "download"} and (not fids or len(fids) > 100):
            raise ValueError("请选择1至100项文件")
        if kind == "share":
            url = share_url(url, passcode)
        if kind == "save":
            url = self._source(source_id)["url"]
        if source_id:
            self._source(source_id)
        if (
            kind == "login"
            and token
            and (len(token) > 4096 or any(char.isspace() for char in token))
        ):
            raise ValueError("授权码格式无效，请只粘贴授权码")
        with self.lock:
            if self.closed:
                raise ValueError("资料服务已关闭")
            for row in self.db.execute("SELECT body FROM tasks").fetchall():
                if json.loads(row[0])["status"] in {"queued", "running"}:
                    raise ValueError("已有夸克任务进行中，请等待或停止后再操作")
            if kind in {"save", "download"}:
                self._check_selection(kind, fids, source_id)
            self.cancel.clear()
            task = {
                "id": str(uuid4()),
                "kind": kind,
                "status": "queued",
                "created_at": time.time(),
                "message": "等待执行",
                "source_id": source_id,
                "result": {},
            }
            self._store(task)
            self.executor.submit(
                self._execute, task["id"], kind, url, parent_fid, page, fids, source_id, token
            )
            return task

    def _check_selection(self, kind, fids, source_id):
        candidates = {}
        for row in self.db.execute("SELECT body FROM tasks ORDER BY rowid"):
            task = json.loads(row[0])
            if task["status"] != "completed" or task["kind"] != (
                "share" if kind == "save" else "browse"
            ):
                continue
            data = task.get("result", {})
            if kind == "save" and data.get("source_id") != source_id:
                continue
            for item in data.get("items", []):
                candidates[item["fid"]] = item
        if any(fid not in candidates for fid in fids):
            raise ValueError("所选文件未经目录查询，请先打开对应目录")
        if kind == "download" and any(candidates[fid]["is_dir"] for fid in fids):
            raise ValueError("请进入文件夹后选择具体文件下载")
        return candidates

    def _update(self, task_id, **values):
        task = self.task(task_id)
        task.update(values)
        self._store(task)

    def _execute(self, task_id, kind, url, parent, page, fids, source_id, token):
        work = self.root / "tasks" / task_id

        def progress(value):
            self._update(task_id, **value)

        def run(args, timeout=60):
            value = self.cli.run(args, work, self.cancel, timeout=timeout, progress=progress)
            notice = (value.get("notice") or {}).get("text", "")
            if notice:
                self._update(task_id, notice=notice)
            return value

        try:
            work.mkdir(parents=True, mode=0o700)
            self._update(
                task_id,
                status="running",
                message="正在执行" if kind != "login" else "正在准备授权链接，可能需要几分钟",
            )
            data = {}
            if kind == "login":
                value = run(["login", "--token", token] if token else ["login", "--verbose"], 360)
                data = {"connected": True}
            elif kind == "account":
                value = run(["get-user-info"])
                data = {"connected": True}
            elif kind == "share":
                value = run(
                    [
                        "share-detail",
                        "--url",
                        url,
                        "--pdir-fid",
                        parent,
                        "--page",
                        str(page),
                        "--size",
                        "50",
                    ]
                )
                raw = value["data"]
                items = file_items(raw.get("files"))
                title = (raw.get("token_info") or {}).get("title") or "夸克分享"
                with self.lock:
                    existing = self.db.execute(
                        "SELECT id FROM sources WHERE url=?", (url,)
                    ).fetchone()
                    source_id = existing[0] if existing else str(uuid4())
                    self.db.execute(
                        "INSERT OR REPLACE INTO sources VALUES(?,?,?)", (source_id, url, str(title))
                    )
                    self.db.commit()
                data = {
                    "items": items,
                    "source_id": source_id,
                    "title": str(title),
                    "parent_fid": parent,
                    "page": page,
                    "has_more": len(items) == 50,
                }
            elif kind == "save":
                value = run(["saveas", "--url", url, "--fid-list", ",".join(fids)], 920)
                raw = value["data"]
                if raw.get("status") != 2:
                    raise QuarkError("云端转存状态尚未确认，请核对网盘后再操作")
                data = {
                    "parent_fid": (raw.get("save_as") or {}).get("to_pdir_fid"),
                    "path": raw.get("save_path", ""),
                    "source_id": source_id,
                }
            elif kind == "browse":
                value = run(["browse", "--parent-fid", parent, "--all"], 300)
                artifacts = value.get("artifacts", [])
                if (
                    len(artifacts) != 1
                    or not artifacts[0]
                    or value["data"].get("hasMore") is not False
                ):
                    raise QuarkError("未取得完整网盘目录，请重试查询")
                path = safe_path(work, artifacts[0])
                if path.stat().st_size > 32 * 1024 * 1024:
                    raise QuarkError("目录列表过大，请缩小查询目录")
                with path.open() as stream:
                    rows = [json.loads(line) for line in stream if line.strip()]
                data = {
                    "items": file_items(rows),
                    "parent_fid": parent,
                    "source_id": source_id,
                    "has_more": False,
                }
            else:
                files, errors = [], []
                with self.lock:
                    candidates = self._check_selection("download", fids, source_id)
                for fid in fids:
                    if self.cancel.is_set():
                        break
                    out = work / str(uuid4())
                    try:
                        out.mkdir(mode=0o700)
                        value = run(["download", "--fid", fid, "--output-dir", str(out)], 3600)
                        raw = value["data"]
                        # 仅登记 CLI 成功返回且大小一致的完成文件，不枚举临时下载文件。
                        path = safe_path(out, raw.get("filePath", ""))
                        size = candidates[fid]["size"]
                        if not path.is_file() or (size is not None and path.stat().st_size != size):
                            raise QuarkError("下载文件未完成或大小不符")
                        size = path.stat().st_size
                        entry = {
                            "id": str(uuid4()),
                            "name": path.name,
                            "size": size,
                            "source_id": source_id,
                            "fid": fid,
                            "task_id": task_id,
                            "path": str(path.relative_to(self.root)),
                        }
                        with self.lock:
                            self.db.execute(
                                "INSERT INTO files VALUES(?,?)",
                                (entry["id"], json.dumps(entry, ensure_ascii=False)),
                            )
                            self.db.commit()
                        files.append({key: val for key, val in entry.items() if key != "path"})
                    except (OSError, ValueError) as exc:
                        errors.append({"fid": fid, "message": str(exc)[:2000]})
                data = {"files": files, "errors": errors}
                if errors or len(files) != len(fids):
                    self._update(
                        task_id,
                        status="partial" if files else "failed",
                        message=f"下载完成 {len(files)}/{len(fids)} 项；请核对失败项",
                        result=data,
                    )
                    return
            self._update(
                task_id,
                status="completed",
                message="云端转存成功，可浏览转存目录后选择下载"
                if kind == "save"
                else "账号连接已验证"
                if kind in {"login", "account"}
                else "操作完成",
                result=data,
            )
        except QuarkError as exc:
            if kind == "login" and exc.code == -118:
                self._update(
                    task_id,
                    status="completed",
                    message="当前账号已授权，无需重复绑定",
                    result={"connected": True},
                    notice=exc.notice,
                )
                return
            self._update(
                task_id,
                status="waiting_auth"
                if exc.authorization_url
                else "cancelled"
                if self.cancel.is_set()
                else "failed",
                message=str(exc),
                code=exc.code,
                notice=exc.notice,
                authorization_url=exc.authorization_url,
            )
        except Exception:
            self._update(
                task_id, status="failed", message="资料操作失败，请检查文件、网络或磁盘后重试"
            )

    def stop(self, task_id):
        with self.lock:
            task = self.task(task_id)
            if task["status"] in {"queued", "running"}:
                self.cancel.set()
            return task

    def file(self, file_id):
        with self.lock:
            row = self.db.execute("SELECT body FROM files WHERE id=?", (file_id,)).fetchone()
            if row is None:
                raise KeyError("找不到参考资料")
            entry = json.loads(row[0])
        path = safe_path(self.root, entry["path"])
        if not path.is_file():
            raise KeyError("资料文件已不存在")
        return path, entry["name"]

    def close(self):
        with self.lock:
            self.closed = True
            self.cancel.set()
        self.executor.shutdown(wait=True, cancel_futures=False)
        self.db.close()
