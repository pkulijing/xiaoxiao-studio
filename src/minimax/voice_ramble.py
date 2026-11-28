"""由播放器就绪和完整播放确认驱动的单段自动续讲。"""

from uuid import uuid4


class VoiceRamble:
    def init_ramble(self):
        self.ramble = self._job().get("conversation_mode") == "ramble"
        self.ramble_enabled = False

    def ramble_state(self, control_id=None):
        job = self._job()
        self.push(
            {
                "type": "ramble_state",
                "paused": job.get("ramble_paused", False),
                **({"control_id": control_id} if control_id is not None else {}),
            }
        )

    def ramble_control(self, kind, control_id=None):
        if control_id is not None and (
            type(control_id) is not int or not 0 <= control_id <= 0x7FFFFFFF
        ):
            raise ValueError("碎碎念控制序号无效")
        if not self.ramble or not self.ready:
            raise ValueError("请在碎碎念模式就绪后操作")
        with self.service.lock:
            job = self._job()
            if kind == "ramble_pause":
                job["ramble_paused"] = True
                self.answer_epoch += 1
                self.pending = None
                self.latest = None
                if job["chat_turns"]:
                    last = job["chat_turns"][-1]
                    if last["status"] in {"waiting", "running", "completed"} and not last.get(
                        "heard_complete"
                    ):
                        last.update(status="interrupted", error="碎碎念已暂停，未播完内容已停止")
            else:
                self.ramble_enabled = True
                if kind == "ramble_continue":
                    job["ramble_paused"] = False
            self.activity = self.service.config.monotonic()
            self.service._save(job)
            self.ramble_state(control_id)
            self._snapshot()
            self.wake.set()

    def schedule_ramble(self):
        # 调用者持有连接锁；生成完成与浏览器确认可按任意顺序到达。
        if not (
            self.ramble
            and self.ramble_enabled
            and self.attached
            and self.ready
            and not self.processing
            and self.pending is None
            and not self.stop.is_set()
        ):
            return
        with self.service.lock:
            job = self._job()
            if job.get("ramble_paused"):
                return
            turns = job["chat_turns"]
            if turns and (
                turns[-1]["status"] in {"waiting", "running"}
                or (turns[-1]["status"] == "completed" and not turns[-1].get("heard_complete"))
            ):
                return
            if len(turns) >= self.MAX_TURNS:
                self.end()
                return
            identifier = str(uuid4())
            turn = {
                "id": identifier,
                "user": "",
                "automatic": True,
                "llm_prompt": (
                    "碎碎念主题："
                    + job["topic"]
                    + "\n"
                    + (
                        "从这个话题自然开讲。"
                        if not turns
                        else "接着已经说过的内容展开一个新细节或相关联想，不重复开场，不等待听众回答。"
                    )
                ),
                "reply": "",
                "chunks": [],
                "status": "waiting",
                "error": None,
                "generated_samples": 0,
                "played_samples": 0,
                "heard_complete": False,
            }
            turns.append(turn)
            self.latest = identifier
            self.answer_epoch += 1
            self.activity = self.service.config.monotonic()
            self.pending = (identifier, None, turn["llm_prompt"])
            self.service._save(job)
            self.push({"type": "speech_start", "turn_id": identifier, "automatic": True})
            self._snapshot()
