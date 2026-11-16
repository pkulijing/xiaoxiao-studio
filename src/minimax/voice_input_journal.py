"""录音块提交后确认；保留原始顺序供去重、恢复和下载。"""


class VoiceInputJournal:
    MAX_BYTES = 32000 * 1800
    MAX_PACKETS = 50000

    def __init__(self, service):
        self.service = service
        with service.lock:
            service.db.execute("""CREATE TABLE IF NOT EXISTS voice_input_packets (
                id INTEGER PRIMARY KEY, job TEXT NOT NULL, stream TEXT NOT NULL,
                sequence INTEGER NOT NULL, flags INTEGER NOT NULL, pcm BLOB NOT NULL,
                UNIQUE(job, stream, sequence))""")
            service.db.execute(
                "CREATE TABLE IF NOT EXISTS voice_input_streams (job TEXT NOT NULL, stream TEXT NOT NULL, sequence INTEGER NOT NULL, samples INTEGER NOT NULL, PRIMARY KEY(job,stream))"
            )
            service.db.execute(
                "CREATE TABLE IF NOT EXISTS voice_input_totals (job TEXT PRIMARY KEY, bytes INTEGER NOT NULL, packets INTEGER NOT NULL)"
            )
            service.db.commit()

    def state(self, job, stream):
        with self.service.lock:
            row = self.service.db.execute(
                "SELECT sequence,samples FROM voice_input_streams WHERE job=? AND stream=?",
                (job, stream),
            ).fetchone()
            return (
                {"sequence": row[0], "samples": row[1]} if row else {"sequence": -1, "samples": 0}
            )

    def append(self, job, stream, sequence, pcm, flags):
        if (
            type(sequence) is not int
            or not 0 <= sequence < self.MAX_PACKETS
            or flags not in {0, 1, 2}
            or not isinstance(pcm, bytes)
            or len(pcm) % 2
            or len(pcm) > 2560
            or (flags in {0, 2} and not pcm)
            or (flags == 1 and pcm)
        ):
            raise ValueError("录音块格式或序号无效")
        with self.service.lock:
            db = self.service.db
            old = db.execute(
                "SELECT pcm,flags FROM voice_input_packets WHERE job=? AND stream=? AND sequence=?",
                (job, stream, sequence),
            ).fetchone()
            if old:
                if old[0] != pcm or old[1] != flags:
                    raise ValueError("重传录音的序号与内容不一致")
                return False
            if sequence != self.state(job, stream)["sequence"] + 1:
                raise ValueError("录音块序号不连续")
            total = db.execute(
                "SELECT bytes,packets FROM voice_input_totals WHERE job=?", (job,)
            ).fetchone()
            size, count = total if total else (0, 0)
            if size + len(pcm) > self.MAX_BYTES or count >= self.MAX_PACKETS:
                raise ValueError("本次通话已达到录音保存上限，请结束后继续新通话")
            try:
                db.execute(
                    "INSERT INTO voice_input_packets(job,stream,sequence,flags,pcm) "
                    "VALUES(?,?,?,?,?)",
                    (job, stream, sequence, flags, pcm),
                )
                state = self.state(job, stream)
                db.execute(
                    "INSERT INTO voice_input_streams VALUES(?,?,?,?) ON CONFLICT(job,stream) DO UPDATE SET sequence=excluded.sequence,samples=excluded.samples",
                    (job, stream, sequence, state["samples"] + len(pcm) // 2),
                )
                db.execute(
                    "INSERT INTO voice_input_totals VALUES(?,?,?) ON CONFLICT(job) DO UPDATE SET bytes=excluded.bytes,packets=excluded.packets",
                    (job, size + len(pcm), count + 1),
                )
                db.commit()
            except BaseException:
                db.rollback()
                raise
            return True

    def audio(self, job, *, upto=9223372036854775807):
        after = 0
        while True:
            with self.service.lock:
                rows = self.service.db.execute(
                    "SELECT id,pcm FROM voice_input_packets WHERE job=? AND id>? AND id<=? "
                    "ORDER BY id LIMIT 128",
                    (job, after, upto),
                ).fetchall()
            if not rows:
                return
            for row in rows:
                after = row[0]
                if row[1]:
                    yield row[1]

    def size(self, job):
        with self.service.lock:
            return self.service.db.execute(
                "SELECT COALESCE(SUM(length(pcm)),0) FROM voice_input_packets WHERE job=?", (job,)
            ).fetchone()[0]

    def delete(self, job):
        with self.service.lock:
            self.service.db.execute("DELETE FROM voice_input_packets WHERE job=?", (job,))
            self.service.db.execute("DELETE FROM voice_input_streams WHERE job=?", (job,))
            self.service.db.execute("DELETE FROM voice_input_totals WHERE job=?", (job,))
            self.service.db.commit()

    def snapshot(self, job):
        with self.service.lock:
            row = self.service.db.execute(
                "SELECT COALESCE(MAX(id),0), COALESCE(SUM(length(pcm)),0) "
                "FROM voice_input_packets WHERE job=?",
                (job,),
            ).fetchone()
            return row[0], row[1]
