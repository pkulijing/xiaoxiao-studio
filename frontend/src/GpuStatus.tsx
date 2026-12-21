import { useEffect, useRef, useState } from "react";
import { request } from "./api";
import "./GpuStatus.css";

type State =
  | "idle"
  | "cached"
  | "running"
  | "reserving"
  | "releasing"
  | "release_failed"
  | "unknown";
type Snapshot = {
  state: State;
  idle_seconds: number;
  label?: string;
  backends: {
    runtime: string;
    state: State;
    owner?: string;
    error?: string;
    free_bytes?: number;
    total_bytes?: number;
  }[];
  last_release?: { runtime: string; state: string; error?: string } | null;
};
const labels: Record<State, string> = {
  idle: "空闲",
  cached: "仅缓存",
  running: "正在使用",
  reserving: "正在预约",
  releasing: "正在释放",
  release_failed: "释放失败",
  unknown: "状态未知",
};

function checkedSnapshot(value: Snapshot): Snapshot {
  if (
    !value ||
    !Object.hasOwn(labels, value.state) ||
    !Array.isArray(value.backends) ||
    value.backends.some(
      (backend) =>
        !backend || typeof backend.runtime !== "string" || !Object.hasOwn(labels, backend.state),
    )
  )
    throw new Error("GPU状态响应无效");
  return value;
}

export function GpuStatus({ csrf }: { csrf: string | null }) {
  const [status, setStatus] = useState<Snapshot | null>(null);
  const [error, setError] = useState("");
  const [releasing, setReleasing] = useState(false);
  const mounted = useRef(false);
  const revision = useRef(0);
  const releaseRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll() {
      const observedRevision = revision.current;
      try {
        const next = await request<Snapshot>("/gpu", null, { signal: controller.signal });
        if (
          !controller.signal.aborted &&
          observedRevision === revision.current &&
          !releaseRequest.current
        ) {
          setStatus(checkedSnapshot(next));
          setError("");
        }
      } catch (err) {
        if (
          !controller.signal.aborted &&
          observedRevision === revision.current &&
          !releaseRequest.current
        ) {
          setStatus(null);
          setError(err instanceof Error ? err.message : "无法读取GPU状态");
        }
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => void poll(), 3000);
      }
    }
    void poll();
    return () => {
      mounted.current = false;
      controller.abort();
      releaseRequest.current?.abort();
      clearTimeout(timer);
    };
  }, []);

  async function release() {
    const controller = new AbortController();
    revision.current += 1;
    releaseRequest.current = controller;
    setReleasing(true);
    setError("");
    try {
      const next = await request<Snapshot>("/gpu/release", csrf, {
        method: "POST",
        signal: controller.signal,
      });
      if (mounted.current && !controller.signal.aborted) setStatus(checkedSnapshot(next));
    } catch (err) {
      if (mounted.current && !controller.signal.aborted)
        setError(err instanceof Error ? err.message : "释放失败，请重试");
    } finally {
      if (mounted.current && !controller.signal.aborted) {
        revision.current += 1;
        releaseRequest.current = null;
        setReleasing(false);
      }
    }
  }
  const state = releasing ? "releasing" : (status?.state ?? "unknown");
  const blocked =
    releasing ||
    !status ||
    ["running", "unknown", "reserving", "releasing"].includes(state) ||
    status.backends.some((backend) => ["running", "unknown"].includes(backend.state));
  return (
    <details className="gpu-status">
      <summary>GPU · {labels[state] ?? labels.unknown}</summary>
      <div className="gpu-status-content">
        {status?.label && <p>算力节点：{status.label}</p>}
        <p>切换页面不释放模型。空闲缓存保留五分钟，新工作流需要显卡时提前让出。</p>
        {status?.backends.map((backend) => (
          <p key={backend.runtime}>
            {backend.owner ?? backend.runtime}：{labels[backend.state]}
            {backend.error && ` · ${backend.error}`}
            {backend.free_bytes != null && backend.total_bytes != null && (
              <>
                {" "}
                · 整卡空闲 {(backend.free_bytes / 1024 ** 3).toFixed(1)} /{" "}
                {(backend.total_bytes / 1024 ** 3).toFixed(1)} GiB
              </>
            )}
          </p>
        ))}
        <p>显存读数包含系统和其他进程，不能单独用于判断任务是否运行或模型是否释放。</p>
        {state === "running" && <p>请先等待任务完成或结束当前会话，再释放资源。</p>}
        {status?.last_release?.state === "confirmed" && (
          <output>{status.last_release.runtime}：释放已确认</output>
        )}
        {error && <output>{error}</output>}
        <button type="button" disabled={blocked || !csrf} onClick={() => void release()}>
          {releasing ? "正在释放…" : state === "release_failed" ? "重试释放" : "释放空闲资源"}
        </button>
      </div>
    </details>
  );
}
