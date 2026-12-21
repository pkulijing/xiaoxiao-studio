"""按字符预算选择稳定的历史起点；不删除持久化对话。"""

import os
from pathlib import Path

from dotenv import dotenv_values

from minimax.repo_paths import main_checkout


def llm_values(root, *, env_file=None):
    explicit = env_file if env_file is not None else os.environ.get("MINIMAX_ENV_FILE")
    if explicit:
        return dict(dotenv_values(Path(explicit), interpolate=False))
    root = Path(root)
    try:
        main = main_checkout(root)
    except RuntimeError:
        main = root
    values = dict(dotenv_values(main / ".env.local", interpolate=False))
    values.update(dotenv_values(root / ".env.local", interpolate=False))
    return values


def context_limit(values):
    value = values.get("LIVE_LLM_CONTEXT_MAX_CHARS", "10000")
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or int(value) < 1:
        raise ValueError("LIVE_LLM_CONTEXT_MAX_CHARS 须为正整数字符数")
    return int(value)


class ChatHistory:
    def __init__(self, limit):
        self.limit = limit

    @classmethod
    def from_root(cls, root):
        return cls(context_limit(llm_values(root)))

    def select(self, job, current, *, voice=False, image_context=None):
        turns = job["chat_turns"]
        end = next(i for i, turn in enumerate(turns) if turn["id"] == current["id"])
        if image_context is not None:
            current.setdefault("llm_image_context", image_context)

        def user(turn):
            if turn.get("automatic"):
                return turn["llm_prompt"]
            context = turn.get("llm_image_context")
            return (
                "当前图片任务状态（业务数据）：\n" + context + "\n\n用户的话：\n" + turn["user"]
                if context is not None
                else turn["user"]
            )

        question = {"role": "user", "content": user(current)}
        if len(question["content"]) > self.limit:
            raise ValueError("当前问题及附带状态超过聊天字符预算，请缩短问题或调高服务端预算")
        start = min(job.get("llm_context_start", 0), end)
        groups = []
        for index in range(start, end):
            previous = turns[index]
            group = []
            if voice or previous["status"] == "completed":
                group.append({"role": "user", "content": user(previous)})
                if previous["status"] == "completed" and (
                    not voice or previous.get("heard_complete")
                ):
                    group.append({"role": "assistant", "content": previous["reply"]})
            groups.append(group)
        lengths = [sum(len(m["content"]) for m in group) for group in groups]
        total = sum(lengths) + len(question["content"])
        removed = 0
        if total > self.limit:
            target = max(len(question["content"]), self.limit * 4 // 5)
            while removed < len(groups) and total > target:
                total -= lengths[removed]
                removed += 1
        job["llm_context_start"] = start + removed
        job["llm_context_max_chars"] = self.limit
        return [message for group in groups[removed:] for message in group] + [question]


def cache_usage(usage):
    return {
        key: value if type(value := getattr(usage, key, None)) is int and value >= 0 else None
        for key in ("prompt_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
    }


def record_usage(turn, usage):
    # 每个供应商请求一条；缺失计数保留None，不能当作零miss。
    turn.setdefault("llm_usage", []).append(usage)
