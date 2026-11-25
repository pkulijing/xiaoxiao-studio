import { useEffect, useState } from "react";
import { type ChatTurn, request } from "./api";

type Event = Record<string, unknown> & { kind: string };
type DiagnosticRequest = {
  request_id: string;
  events: Event[];
  status?: string;
  truncated?: boolean;
  cleaned?: boolean;
};
type Diagnostics = {
  retention_days: number;
  turns: { turn_id: string; requests: DiagnosticRequest[] }[];
};
type Turn = Pick<ChatTurn, "id" | "llm_diagnostic_error">;
type Props = { jobId: string; turns?: Turn[]; unavailable?: boolean };

function object(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" ? (value as Record<string, unknown>) : {};
}
function choices(event: Event): Record<string, unknown>[] {
  const chunk = object(event.chunk);
  return Array.isArray(chunk.choices) ? chunk.choices.map(object) : [];
}
function hasToolCall(event: Event) {
  return choices(event).some((choice) => {
    const delta = object(choice.delta ?? choice.message);
    return Array.isArray(delta.tool_calls) && delta.tool_calls.length > 0;
  });
}
function RequestSummary({ value }: { value: DiagnosticRequest }) {
  const endings = value.events.filter((event) => event.kind === "end");
  const reasons = value.events
    .flatMap(choices)
    .flatMap((choice) => (typeof choice.finish_reason === "string" ? [choice.finish_reason] : []));
  const receipts = value.events.filter((event) => event.kind === "tool_result");
  const labels: Record<string, string> = {
    recording: "采集中",
    complete: "完成",
    completed: "完成",
    interrupted: "已打断",
    error: "错误",
    closed: "响应未完整结束",
    incomplete: "响应未完整结束",
    truncated: "已截断",
    cleaned: "已清理",
  };
  return (
    <div>
      <p>
        请求 {value.request_id}：
        {value.events.some(hasToolCall) ? "返回了工具调用" : "现存记录未见工具调用"}； 结束状态：
        {endings.map((event) => labels[String(event.status)] ?? String(event.status)).join("、") ||
          labels[value.status ?? ""] ||
          "未知"}
        ； finish_reason：{[...new Set(reasons)].join("、") || "未记录"}。
      </p>
      {value.truncated && <p>响应记录已截断，证据不完整。</p>}
      {value.cleaned && <p>响应明细已清理（过期或容量清理），证据不完整。</p>}
      {receipts.length ? (
        receipts.map((receipt, index) => (
          <p key={`${receipt.call_id ?? "receipt"}-${index}`}>
            工具受理结果：{JSON.stringify(receipt.receipt ?? receipt.result ?? receipt)}
          </p>
        ))
      ) : (
        <p>未记录工具受理结果。</p>
      )}
      <details>
        <summary>请求与响应 JSON（{value.request_id}）</summary>
        <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {JSON.stringify(value, null, 2)}
        </pre>
      </details>
    </div>
  );
}

function DiagnosticsPanel({ jobId, turns = [] }: Props) {
  const [open, setOpen] = useState(false);
  const [reload, setReload] = useState(0);
  const [data, setData] = useState<Diagnostics | null>(null);
  const [error, setError] = useState("");
  // biome-ignore lint/correctness/useExhaustiveDependencies: reload 是用户显式刷新信号，禁止随通话更新自动读取完整诊断。
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setData(null);
    setError("");
    void request<Diagnostics>(`/voice-calls/${encodeURIComponent(jobId)}/diagnostics`, null, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setData(value);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted)
          setError(reason instanceof Error ? reason.message : "读取诊断失败");
      });
    return () => controller.abort();
  }, [jobId, open, reload]);
  const turnIds = [
    ...new Set([
      ...turns.map((turn) => turn.id),
      ...(data?.turns.map((turn) => turn.turn_id) ?? []),
    ]),
  ];
  return (
    <section aria-label="语音调用诊断">
      {turns
        .filter((turn) => turn.llm_diagnostic_error)
        .map((turn) => (
          <p role="alert" key={turn.id}>
            诊断采集失败：{turn.llm_diagnostic_error}
          </p>
        ))}
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "收起调用诊断" : "调用诊断"}
      </button>
      {open && (
        <div>
          <button type="button" onClick={() => setReload((value) => value + 1)}>
            刷新诊断
          </button>
          <a href={`/api/voice-calls/${encodeURIComponent(jobId)}/diagnostics?download=true`}>
            下载诊断 JSON
          </a>
          {error && <p role="alert">{error}</p>}
          {!data && !error && <p>正在读取诊断…</p>}
          {data && (
            <>
              <p className="hint">
                诊断默认保留 {data.retention_days}{" "}
                天，也可能因容量限制提前清理。未记录结束原因时无法确定模型为何未调用工具。
              </p>
              {!turnIds.length && <p>此对话没有已采集的调用诊断。</p>}
              {turnIds.map((turnId, index) => {
                const diagnostic = data.turns.find((turn) => turn.turn_id === turnId);
                return (
                  <section key={turnId} aria-label={`第 ${index + 1} 轮调用诊断`}>
                    <p>
                      第 {index + 1} 轮（{turnId}）：
                      {diagnostic?.requests.length
                        ? `${diagnostic.requests.length} 次请求`
                        : "未采集调用诊断"}
                    </p>
                    {diagnostic?.requests.map((value) => (
                      <RequestSummary key={value.request_id} value={value} />
                    ))}
                  </section>
                );
              })}
            </>
          )}
        </div>
      )}
    </section>
  );
}

export function VoiceDiagnostics(props: Props) {
  if (props.unavailable) return null;
  return <DiagnosticsPanel key={props.jobId} {...props} />;
}
