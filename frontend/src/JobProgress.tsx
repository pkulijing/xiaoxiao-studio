import { useEffect, useState } from "react";
import type { Job } from "./api";

const phases: Record<string, string> = {
  waiting: "等待进度同步",
  loading: "加载模型／输入",
  processing: "正在处理",
  sampling: "采样",
  decoding: "视频／图片解码",
  music_planning: "编排与音频编码",
  saving: "保存作品",
  finalizing: "成片整理中",
};

function duration(seconds: number) {
  const safe = Math.max(0, Math.floor(seconds));
  return safe < 60 ? `${safe}秒` : `${Math.floor(safe / 60)}分${safe % 60}秒`;
}

export function JobProgress({ job, now }: { job: Job; now?: number }) {
  const [clock, setClock] = useState(Date.now);
  const active = ["waiting", "submitting", "queued", "running", "unknown"].includes(job.status);
  useEffect(() => {
    if (!active || now !== undefined) return;
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active, now]);
  if (!active) return null;
  if (job.status === "waiting")
    return (
      <section className="job-progress" aria-label="任务等待状态">
        <p>等待执行{job.queue_position != null && ` · 队列第 ${job.queue_position} 位`}</p>
        {job.waiting_reason && <p className="hint">{job.waiting_reason}</p>}
        <p className="hint">轮到后会自动开始，可以放心离开页面。</p>
      </section>
    );
  if (job.workflow === "voice_chat")
    return (
      <div className="job-progress">
        <div className="working">
          <span className="pulse" />
          <span>
            {job.chat_phase === "ready"
              ? "通话进行中"
              : job.chat_phase === "thinking"
                ? "正在思考回答"
                : job.chat_phase === "transcribing"
                  ? "正在识别话语"
                  : "正在准备通话"}
          </span>
        </div>
      </div>
    );
  const progress = job.progress;
  const timestamp = now ?? clock;
  const value = progress?.value;
  const maximum = progress?.max;
  const percent =
    value != null &&
    maximum != null &&
    Number.isFinite(value) &&
    Number.isFinite(maximum) &&
    maximum > 0 &&
    value >= 0 &&
    value <= maximum
      ? Math.floor((value / maximum) * 100)
      : undefined;
  const phase =
    job.status === "queued"
      ? "等待开始生成"
      : job.status === "submitting"
        ? "正在提交"
        : job.status === "unknown"
          ? "等待电脑确认任务状态，请勿重复创建。"
          : progress
            ? progress.phase === "decoding" && job.workflow === "music"
              ? "音频解码"
              : (phases[progress.phase] ?? "正在处理")
            : "正在生成，可以放心离开页面。";
  const showCount = percent !== undefined && job.status === "running";
  const created = Date.parse(job.created_at);
  const updated = progress?.updated_at ? Date.parse(progress.updated_at) : NaN;
  return (
    <div className="job-progress">
      <div className="working">
        <span className="pulse" />
        <span>{showCount ? `${phase} ${value}/${maximum} · ${percent}%` : phase}</span>
      </div>
      {progress && job.status === "running" && (
        <progress aria-label="当前阶段进度" max={100} value={showCount ? percent : undefined} />
      )}
      <div className="hint progress-details">
        {Number.isFinite(created) && <span>已用 {duration((timestamp - created) / 1000)}</span>}
        {Number.isFinite(updated) && (
          <span>最近更新 {duration((timestamp - updated) / 1000)}前</span>
        )}
      </div>
      {showCount && <p className="hint">百分比仅表示当前阶段，之后仍需处理和保存。</p>}
      {progress?.connection === "reconnecting" && (
        <p className="hint">进度连接中断，正在重连；任务状态仍在独立核对。</p>
      )}
      {progress?.connection === "syncing" && (
        <p className="hint">已连接，等待新的进度事件；暂未收到计数不代表任务卡住。</p>
      )}
    </div>
  );
}
