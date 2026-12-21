"""模型目录调度、网站配置和有界试用；不介入普通作品历史。"""

import json
import math
import os
import tempfile
import threading
import uuid
from contextlib import suppress
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import httpx
from openrouter_watch import CatalogueClient, Model, Monitor, group_models
from openrouter_watch.errors import WatchError
from openrouter_watch.state_store import StateStore

from minimax.llm_policy import FREE_MODEL
from minimax.llm_settings import LlmSettings
from minimax.llm_text import LlmTextSource
from minimax.origins import Origins


class ModelServices:
    INTERVAL = 6 * 60 * 60

    def __init__(
        self,
        config,
        *,
        settings=None,
        catalogue_factory=CatalogueClient,
        key_transport=None,
        llm_factory=LlmTextSource,
        interval=INTERVAL,
    ):
        self.settings = settings or LlmSettings(
            config.repo_root, env_file=config.env_file, lock_dir=config.data_dir
        )
        self.directory = Path(config.data_dir) / "models"
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.snapshot = self.directory / "catalogue.json"
        self.report_path = self.directory / "report.json"
        self.trial_path = self.directory / "trials.json"
        self.clock = config.clock
        self.monotonic = config.monotonic
        self.catalogue_factory = catalogue_factory
        self.key_transport = key_transport
        self.llm_factory = llm_factory
        self.interval = interval
        self._lock = threading.RLock()
        self._trial_lock = threading.Lock()
        self._check_lock = threading.Lock()
        self._stop = threading.Event()
        self._refresh_thread = None
        self._schedule_thread = None
        self._active_client = None
        self._last_attempt = None
        self._error = None
        self._report = {
            "checked_at": None,
            "counts": {"total": 0, "free": 0, "stealth": 0},
            "reports": [],
            "free_candidates": [],
            "stealth_candidates": [],
            "free_groups": {"language": [], "vision": []},
            "stealth_groups": {"language": [], "vision": []},
            "events": [],
        }
        self._trials = []
        self._restore()

    def _snapshot_reports(self, path=None):
        snapshot = StateStore(path or self.snapshot).load()
        if snapshot is None:
            return None
        if snapshot.get("schema_version") != 1 or not isinstance(snapshot.get("models"), dict):
            raise ValueError("目录缓存格式无效")
        checked = datetime.fromisoformat(snapshot["checked_at"])
        if checked.utcoffset() is None:
            raise ValueError("目录缓存时间无效")
        reports, models = [], []
        for identifier, record in snapshot["models"].items():
            model = Model.from_dict(record["model"])
            if model.id != identifier or type(record["present"]) is not bool:
                raise ValueError("目录缓存模型无效")
            first = datetime.fromisoformat(record["first_seen"])
            last = datetime.fromisoformat(record["last_seen"])
            if not first <= last <= checked:
                raise ValueError("目录缓存时间无效")
            if record["present"]:
                models.append(model)
                reports.append(
                    {
                        **model.to_report(),
                        "first_seen": record["first_seen"],
                        "last_seen": record["last_seen"],
                    }
                )
        if not reports:
            raise ValueError("目录缓存为空")
        reports.sort(key=lambda model: model["id"])
        free = [model for model in reports if model["free_candidate"]]
        stealth = [model for model in reports if model["stealth_status"] == "candidate"]
        by_id = {report["id"]: report for report in reports}

        def groups(predicate):
            return {
                key: [by_id[model.id] for model in items]
                for key, items in group_models(
                    [model for model in models if predicate(model)]
                ).items()
            }

        return {
            "checked_at": snapshot["checked_at"],
            "reports": reports,
            "free_candidates": free,
            "stealth_candidates": stealth,
            "free_groups": groups(lambda model: model.free_candidate),
            "stealth_groups": groups(lambda model: model.stealth_status == "candidate"),
            "counts": {"total": len(reports), "free": len(free), "stealth": len(stealth)},
            "events": [],
        }

    def _restore(self):
        try:
            restored = self._snapshot_reports()
            if restored is not None:
                self._report = restored
            if self.report_path.exists():
                metadata = json.loads(self.report_path.read_text())
                if metadata.get("checked_at") == self._report["checked_at"]:
                    events = metadata.get("events", [])
                    if isinstance(events, list):
                        self._report["events"] = events
                if metadata.get("failed"):
                    self._error = "上次目录刷新失败；保留最近成功结果，请重试"
        except (OSError, ValueError, KeyError, TypeError, WatchError):
            self._error = "目录缓存不可用，请手动刷新；原缓存未覆盖"
        try:
            if self.trial_path.exists():
                trials = json.loads(self.trial_path.read_text())
                if not isinstance(trials, list) or any(
                    not isinstance(item, dict) or item.get("origin") not in {"user", "development"}
                    for item in trials
                ):
                    raise ValueError("试用缓存无效")
                self._trials = trials[-20:]
        except (OSError, ValueError, TypeError):
            self._trials = []

    def _write_json(self, path, value):
        temporary = None
        try:
            fd, filename = tempfile.mkstemp(prefix=path.name + ".", dir=self.directory)
            temporary = Path(filename)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)

    def _stale(self):
        timestamp = self._report["checked_at"]
        if not timestamp or self._error:
            return True
        age = self.clock() - datetime.fromisoformat(timestamp).timestamp()
        return age < 0 or age >= self.interval

    def catalogue_status(self):
        with self._lock:
            return deepcopy(
                {
                    **self._report,
                    "error": self._error,
                    "refreshing": bool(self._refresh_thread and self._refresh_thread.is_alive()),
                    "stale": self._stale(),
                }
            )

    def status(self, *, origin="user"):
        Origins.validate(origin, allow_all=True)
        with self._lock:
            trials = [
                trial for trial in self._trials if origin == "all" or trial["origin"] == origin
            ]
            return {
                "settings": self.settings.public(),
                "catalogue": self.catalogue_status(),
                "trials": deepcopy(list(reversed(trials))),
            }

    def refresh(self):
        with self._lock:
            if self._stop.is_set():
                raise ValueError("模型服务正在关闭")
            if not self._refresh_thread or not self._refresh_thread.is_alive():
                self._last_attempt = self.clock()
                self._refresh_thread = threading.Thread(
                    target=self._refresh, name="model-catalogue", daemon=True
                )
                self._refresh_thread.start()
            return self.catalogue_status()

    def _refresh(self):
        staging = None
        try:
            # Monitor 原生负责差分和状态验证；临时快照让关闭后的迟到网络结果无法发布。
            fd, filename = tempfile.mkstemp(prefix=".catalogue-stage-", dir=self.directory)
            staging = Path(filename)
            with os.fdopen(fd, "wb") as stream:
                if self.snapshot.exists():
                    stream.write(self.snapshot.read_bytes())
            if not staging.stat().st_size and not self.snapshot.exists():
                staging.unlink()
            with self.catalogue_factory() as client:
                with self._lock:
                    if self._stop.is_set():
                        return
                    self._active_client = client
                result = Monitor(
                    client, clock=lambda: datetime.fromtimestamp(self.clock(), UTC)
                ).check(staging)
            report = self._snapshot_reports(staging)
            report["events"] = result["events"]
            with self._lock:
                if self._stop.is_set():
                    return
                self._write_json(
                    self.report_path,
                    {
                        "checked_at": report["checked_at"],
                        "events": report["events"],
                        "failed": False,
                    },
                )
                os.replace(staging, self.snapshot)
                self._report, self._error = report, None
        except Exception:
            # 供应商正文与异常可能包含敏感数据，不把它们送到页面或日志。
            with self._lock:
                if self._stop.is_set():
                    return
                self._error = "OpenRouter 目录刷新失败；保留最近成功结果，请稍后重试"
                with suppress(OSError):
                    self._write_json(
                        self.report_path,
                        {
                            "checked_at": self._report["checked_at"],
                            "events": self._report["events"],
                            "failed": True,
                        },
                    )
        finally:
            with self._lock:
                self._active_client = None
            if staging:
                staging.unlink(missing_ok=True)
                Path(str(staging) + ".lock").unlink(missing_ok=True)

    def wait_for_refresh(self, timeout):
        with self._lock:
            thread = self._refresh_thread
        if thread:
            thread.join(timeout)

    def refresh_if_stale(self):
        with self._lock:
            if self._stop.is_set() or not self._stale():
                return False
            self.refresh()
            return True

    def start(self):
        with self._lock:
            if self._schedule_thread or self._stop.is_set():
                return
            self.refresh_if_stale()
            self._schedule_thread = threading.Thread(
                target=self._schedule, name="model-schedule", daemon=True
            )
            self._schedule_thread.start()

    def _next_refresh_delay(self):
        with self._lock:
            now = self.clock()
            if self._last_attempt is not None and self._error:
                return max(0, min(self.interval, self._last_attempt + self.interval - now))
            checked = self._report["checked_at"]
            if not checked:
                return self.interval if self._last_attempt is not None else 0
            timestamp = datetime.fromisoformat(checked).timestamp()
            if timestamp > now:
                return 0
            return max(0, timestamp + self.interval - now)

    def _schedule(self):
        while not self._stop.is_set():
            # 正在刷新时短暂等待，避免到期瞬间反复唤醒。
            delay = self._next_refresh_delay()
            with self._lock:
                if self._refresh_thread and self._refresh_thread.is_alive():
                    delay = max(1, delay)
            if self._stop.wait(delay):
                break
            self.refresh_if_stale()

    def close(self):
        self._stop.set()
        with self._lock:
            client = self._active_client
        if client is not None:
            with suppress(Exception):
                client.close()
        if self._schedule_thread:
            self._schedule_thread.join(1)
        self.wait_for_refresh(1)

    def _selected_model(self, identifier, group=None):
        if identifier == FREE_MODEL:
            if group == "language":
                raise ValueError("免费自动路由属于视觉基础配置，纯语言可留空沿用")
            return None
        if not isinstance(identifier, str):
            raise ValueError("请选择目录中已确认的免费聊天模型")
        with self._lock:
            selected = next(
                (
                    report
                    for report in self._report["free_candidates"]
                    if report["id"] == identifier
                ),
                None,
            )
        if selected is None or selected.get("capability_group") not in {"language", "vision"}:
            raise ValueError("请选择目录中已确认的免费聊天模型")
        if group is not None and selected["capability_group"] != group:
            label = "视觉多模态" if group == "vision" else "纯语言"
            raise ValueError(f"请选择已确认的免费{label}模型")
        return selected

    def save_settings(self, body):
        if not isinstance(body, dict) or body.keys() - {
            "api_key",
            "provider",
            "policy",
            "model",
            "vision_model",
            "language_model",
        }:
            raise ValueError("模型设置字段无效")
        if any(
            not isinstance(value, str) and not (key == "language_model" and value is None)
            for key, value in body.items()
        ):
            raise ValueError("模型设置字段须为文字")
        current = self.settings.public()
        provider = body.get("provider", current["provider"])
        if provider not in {"openrouter", "legacy"}:
            raise ValueError("渠道无效")
        visual = body.get("vision_model", current["vision_model"])
        language = body.get("language_model", current["language_model"])
        if "model" in body:
            if body.keys() & {"vision_model", "language_model"}:
                raise ValueError("单模型与分类模型设置不能同时提交")
            selected = self._selected_model(body["model"])
            if selected and selected["capability_group"] == "language":
                language = body["model"]
            else:
                visual, language = body["model"], None
        if provider == "openrouter":
            self._selected_model(visual, "vision")
            if language:
                self._selected_model(language, "language")
        return self.settings.save(
            api_key=body.get("api_key", ""),
            provider=provider,
            policy=body.get(
                "policy", "free_first" if current["policy"] == "legacy" else current["policy"]
            ),
            vision_model=visual,
            language_model=language,
        )

    def check_connection(self):
        key = self.settings.values().get("OPENROUTER_API_KEY")
        if not key:
            return {"available": False, "error": "请先保存 OpenRouter API Key"}
        if not self._check_lock.acquire(blocking=False):
            raise ValueError("正在检查连接，请稍后重试")
        try:
            with httpx.Client(
                timeout=10, transport=self.key_transport, follow_redirects=False
            ) as client:
                response = client.get(
                    "https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"}
                )
                if response.status_code in {401, 403}:
                    return {"available": False, "error": "OpenRouter 密钥无效或已过期"}
                response.raise_for_status()
                data = response.json().get("data")
                if (
                    not isinstance(data, dict)
                    or not isinstance(data.get("label"), str)
                    or not isinstance(data.get("is_free_tier"), bool)
                ):
                    raise ValueError("无效响应")
                return {"available": True, "error": None}
        except (httpx.HTTPError, ValueError, AttributeError):
            return {"available": False, "error": "OpenRouter 连接检查失败，请稍后重试"}
        finally:
            self._check_lock.release()

    @staticmethod
    def _usage(source):
        raw = getattr(source, "last_usage", None) or {}
        usage = {}
        for key in ("model", "provider", "requested_model", "policy", "route"):
            value = raw.get(key)
            usage[key] = value[:200] if isinstance(value, str) else None
        for key in (
            "cost_usd",
            "prompt_tokens",
            "completion_tokens",
            "elapsed_seconds",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
        ):
            value = raw.get(key)
            usage[key] = (
                value
                if type(value) in {int, float} and math.isfinite(value) and value >= 0
                else None
            )
        usage["fallback"] = raw.get("fallback") if type(raw.get("fallback")) is bool else None
        return usage

    def try_model(self, prompt, *, model=None, route="language"):
        if (
            not isinstance(prompt, str)
            or not 1 <= len(prompt.strip()) <= 2000
            or len(prompt) > 2000
        ):
            raise ValueError("试用文字须为 1–2000 字")
        if not isinstance(route, str) or route not in {"language", "vision"}:
            raise ValueError("试用用途须为 language 或 vision")
        if model is not None:
            self._selected_model(model, route)
        if self._stop.is_set():
            raise ValueError("模型服务正在关闭")
        if not self._trial_lock.acquire(blocking=False):
            raise ValueError("已有模型试用正在进行，请等待完成")
        origin = Origins.current()
        trial = {
            "id": uuid.uuid4().hex,
            "origin": origin,
            "route": route,
            "prompt": prompt.strip(),
            "text": "",
            "status": "failed",
            "error": None,
            "created_at": datetime.fromtimestamp(self.clock(), UTC).isoformat(),
            "usage": {},
        }
        source = None
        chunks = []
        try:
            values = {**self.settings.values(), "_LLM_ROUTE": route}
            if model is not None:
                values["LIVE_LLM_PROVIDER"] = "openrouter"
                if route == "vision":
                    values["OPENROUTER_VISION_MODEL"] = model
                else:
                    values["OPENROUTER_LANGUAGE_MODEL"] = model
            source = self.llm_factory(values)
            deadline = self.monotonic() + 60

            def check():
                if self._stop.is_set() or self.monotonic() > deadline:
                    raise InterruptedError("试用已取消或超时")

            size = 0
            for chunk in source._stream(
                [
                    {
                        "role": "system",
                        "content": "请简洁回答用户的问题，只给出正文，不输出思考过程。",
                    },
                    {"role": "user", "content": prompt.strip()},
                ],
                512,
                check,
                wait_budget=60,
            ):
                size += len(chunk)
                if size > 8192:
                    raise ValueError("试用输出过长")
                chunks.append(chunk)
            trial["text"] = "".join(chunks)
            if not trial["text"].strip():
                raise ValueError("模型返回空正文")
            trial["status"] = "completed"
        except Exception:
            trial["text"] = "".join(chunks)
            trial["error"] = "模型试用失败，请检查密钥、额度或稍后重试"
        finally:
            try:
                if source is not None:
                    trial["usage"] = self._usage(source)
                with self._lock:
                    self._trials = [*self._trials, trial][-20:]
                    self._write_json(self.trial_path, self._trials)
            finally:
                self._trial_lock.release()
        return deepcopy(trial)
