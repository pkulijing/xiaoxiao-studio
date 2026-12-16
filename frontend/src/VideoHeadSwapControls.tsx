import type { Job } from "./api";

const segmentStatusNames: Record<string, string> = {
  pending: "等待生成",
  submitting: "正在提交",
  queued: "排队中",
  running: "生成中",
  completed: "已生成",
  failed: "失败",
  unknown: "待核对",
};

const formatSeconds = (seconds: number) => Number(seconds.toFixed(1));

export function VideoHeadSwapControls({
  job,
  disabled,
  onAction,
  label = "换头分段进度",
}: {
  job: Job;
  disabled: boolean;
  onAction: (action: "resume" | "stop") => Promise<void>;
  label?: string;
}) {
  const segments = job.segments ?? [];
  const active = ["submitting", "queued", "running"].includes(job.status);
  const unknown = job.status === "unknown" || segments.some((row) => row.status === "unknown");
  return (
    <section aria-label={label}>
      <p>
        {segments.filter((row) => row.status === "completed").length}/{segments.length} 段已生成
        {job.seconds != null && ` · 总长 ${formatSeconds(job.seconds)} 秒`}
      </p>
      {segments.map((row) => (
        <p key={row.index}>
          第 {row.index + 1} 段 · {formatSeconds(row.seconds)} 秒 ·{" "}
          {segmentStatusNames[row.status] ?? "处理中"}
        </p>
      ))}
      {unknown && <p className="hint">正在核对后台状态，请等待确认，避免重复生成。</p>}
      {active && (
        <button
          type="button"
          disabled={disabled || job.stop_requested}
          onClick={() => void onAction("stop")}
        >
          {job.stop_requested ? "已请求停止，等待当前段完成" : "完成当前段后停止"}
        </button>
      )}
      {job.status === "failed" && !unknown && (
        <button type="button" disabled={disabled} onClick={() => void onAction("resume")}>
          继续分段处理或重新合并
        </button>
      )}
      {job.status !== "completed" && (
        <p className="hint">成功片段会保留。关闭页面后可从历史继续查看。</p>
      )}
    </section>
  );
}
