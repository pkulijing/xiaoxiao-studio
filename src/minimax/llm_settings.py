"""主目录凭据与策略的受控更新；公开状态从不包含密钥。"""

import os
import tempfile
from pathlib import Path

from dotenv import dotenv_values, set_key
from filelock import FileLock

from minimax.llm_policy import FREE_MODEL, PAID_MODEL, openrouter_models, resolve_llm
from minimax.repo_paths import main_checkout


class LlmSettings:
    KEYS = {
        "LIVE_LLM_PROVIDER",
        "OPENROUTER_API_KEY",
        "OPENROUTER_MODEL",
        "OPENROUTER_POLICY",
        "OPENROUTER_MODEL_VISION",
        "OPENROUTER_VISION_MODEL",
        "OPENROUTER_LANGUAGE_MODEL",
    }

    def __init__(self, root, *, main_root=None, env_file=None, lock_dir=None):
        self.root = Path(root)
        env_override = env_file if env_file is not None else os.environ.get("MINIMAX_ENV_FILE")
        self._explicit_env = Path(env_override) if env_override else None
        if main_root is None:
            if self._explicit_env is not None:
                main_root = self._explicit_env.parent
            else:
                try:
                    main_root = main_checkout(self.root)
                except RuntimeError:
                    main_root = self.root
        self.main = Path(main_root)
        self.path = (
            self._explicit_env if self._explicit_env is not None else self.main / ".env.local"
        )
        self.lock_dir = (
            Path(lock_dir)
            if lock_dir is not None
            else (
                self._explicit_env.parent
                if self._explicit_env is not None
                else self.main / ".mobile-data"
            )
        )

    def values(self):
        values = dict(dotenv_values(self.path, interpolate=False))
        if self._explicit_env is None and self.root != self.main:
            values.update(dotenv_values(self.root / ".env.local", interpolate=False))
        return values

    def public(self):
        values = self.values()
        resolved = resolve_llm(values)
        return {
            **openrouter_models(values),
            "language_effective_model": resolved["model"],
            "provider": resolved["provider"],
            "model": resolved["model"],
            "policy": resolved["policy"],
            "fallback": resolved["fallback"],
            "key_configured": bool(values.get("OPENROUTER_API_KEY")),
            "legacy_available": bool(
                values.get("LIVE_LLM_API_KEY")
                and values.get("LIVE_LLM_BASE_URL")
                and values.get("LIVE_LLM_MODEL")
            ),
            "vision": resolved["vision"],
            "paid_model": PAID_MODEL,
        }

    def save(
        self,
        *,
        api_key="",
        provider="openrouter",
        policy="free_first",
        model=None,
        vision=False,
        vision_model=None,
        language_model=None,
    ):
        if provider not in {"openrouter", "legacy"} or policy not in {"free_first", "free_only"}:
            raise ValueError("渠道或策略无效")
        if vision_model is None:
            # 兼容旧的单模型调用；新网站始终提交两个明确的配置槽位。
            model = model or FREE_MODEL
            old_visual = vision or model in {FREE_MODEL, PAID_MODEL}
            vision_model = model if old_visual else FREE_MODEL
            if language_model is None and not old_visual:
                language_model = model
        models = openrouter_models(
            {"OPENROUTER_VISION_MODEL": vision_model, "OPENROUTER_LANGUAGE_MODEL": language_model}
        )
        if (
            not isinstance(api_key, str)
            or len(api_key) > 1024
            or any(char.isspace() or ord(char) < 32 for char in api_key)
        ):
            raise ValueError("密钥不能包含空格、换行或控制字符")
        if self.path.is_symlink():
            raise ValueError("密钥配置不能是符号链接")
        if (
            self._explicit_env is None
            and self.root != self.main
            and self.KEYS & dotenv_values(self.root / ".env.local", interpolate=False).keys()
        ):
            raise ValueError("当前工作树存在 LLM 配置覆盖，请先处理覆盖后再保存共享设置")
        updates = {
            "LIVE_LLM_PROVIDER": provider,
            "OPENROUTER_POLICY": policy,
            "OPENROUTER_VISION_MODEL": models["vision_model"],
            "OPENROUTER_LANGUAGE_MODEL": models["language_model"] or "",
        }
        if api_key:
            updates["OPENROUTER_API_KEY"] = api_key
        directory = self.lock_dir
        temporary = None
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with FileLock(directory / "llm-settings.lock", timeout=5):
                if self.path.is_symlink():
                    raise ValueError("密钥配置不能是符号链接")
                existing = self.path.read_text() if self.path.exists() else ""
                candidate = dict(dotenv_values(self.path, interpolate=False))
                candidate.update(updates)
                if provider == "openrouter" and not candidate.get("OPENROUTER_API_KEY"):
                    raise ValueError("请先填写 OpenRouter API Key")
                if provider == "legacy" and not all(
                    candidate.get(key)
                    for key in ("LIVE_LLM_BASE_URL", "LIVE_LLM_MODEL", "LIVE_LLM_API_KEY")
                ):
                    raise ValueError("原有 LLM 配置不完整")
                fd, name = tempfile.mkstemp(prefix=".env-update-", dir=self.path.parent)
                temporary = Path(name)
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    stream.write(existing)
                for key, value in updates.items():
                    changed, _, _ = set_key(temporary, key, value, quote_mode="always")
                    if not changed:
                        raise ValueError("LLM 设置未保存")
                temporary.chmod(0o600)
                with temporary.open("rb") as stream:
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
        except OSError as error:
            raise ValueError("无法保存 LLM 设置，请检查配置文件权限") from error
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)
        return self.public()
