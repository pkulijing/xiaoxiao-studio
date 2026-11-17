import { useCallback, useEffect, useRef, useState } from "react";
import { request } from "./api";
import { useOriginScope } from "./OriginScope";

type NamingStatus = {
  total: number;
  titled: number;
  pending: number;
  fallback: number;
  without_prompt: number;
  available: boolean;
};

export function ResultNaming({
  csrf,
  onChanged,
  revision = 0,
}: {
  csrf: string | null;
  onChanged: () => void;
  revision?: number;
}) {
  const { origin } = useOriginScope();
  const [value, setStatus] = useState<NamingStatus | null>(null);
  const [statusOrigin, setStatusOrigin] = useState(origin);
  const status = statusOrigin === origin ? value : null;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const alive = useRef(false);
  const controller = useRef<AbortController | null>(null);
  const changed = useRef(onChanged);
  const previous = useRef("");
  const version = useRef(0);
  const scope = useRef(origin);
  const query = origin === "user" ? "" : `?origin=${origin}`;
  changed.current = onChanged;

  const apply = useCallback(
    (value: NamingStatus) => {
      if (typeof value.total !== "number" || typeof value.pending !== "number") {
        throw new Error("结果命名状态暂不可用");
      }
      const signature = JSON.stringify(value);
      if (previous.current && signature !== previous.current) changed.current();
      previous.current = signature;
      setStatus(value);
      setStatusOrigin(origin);
    },
    [origin],
  );

  useEffect(() => {
    void revision;
    if (scope.current !== origin) {
      scope.current = origin;
      previous.current = "";
      setStatus(null);
      setError("");
      setLoadError("");
    }
    // 替换控制器会取消旧补名请求，同时结束它持有的忙碌状态。
    setBusy(false);
    alive.current = true;
    const abort = new AbortController();
    controller.current = abort;
    let current = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function load() {
      const token = ++version.current;
      try {
        const value = await request<NamingStatus>(`/result-names${query}`, null, {
          signal: abort.signal,
        });
        if (current && token === version.current) {
          apply(value);
          setLoadError("");
        }
      } catch {
        if (current) setLoadError("暂时无法读取结果命名进度，稍后自动刷新。");
      } finally {
        if (current) timer = setTimeout(() => void load(), 3000);
      }
    }
    void load();
    return () => {
      current = false;
      alive.current = false;
      abort.abort();
      clearTimeout(timer);
    };
  }, [revision, apply, origin, query]);

  async function retry() {
    if (busy) return;
    const token = ++version.current;
    setBusy(true);
    setError("");
    const abort = controller.current;
    try {
      const value = await request<NamingStatus>(`/result-names/retry${query}`, csrf, {
        method: "POST",
        signal: abort?.signal,
      });
      if (alive.current && controller.current === abort && token === version.current) {
        apply(value);
        changed.current();
      }
    } catch (cause) {
      if (alive.current && controller.current === abort)
        setError(cause instanceof Error ? cause.message : "补名暂不可用");
    } finally {
      if (alive.current && controller.current === abort) setBusy(false);
    }
  }

  return (
    <section className="notice" aria-label="结果自动命名">
      <p>新旧生成结果自动命名，后台补充内容短标题，不影响预览和下载。</p>
      {status && (
        <output>
          共 {status.total} 个结果 · 内容标题 {status.titled} · 待处理 {status.pending} · 仅功能名{" "}
          {status.fallback} · 无文字 {status.without_prompt}
        </output>
      )}
      {status && !status.available && (
        <p className="hint">尚未配置内容命名服务，已保留功能名称。</p>
      )}
      {loadError && <p className="hint">{loadError}</p>}
      {error && <p role="alert">{error}</p>}
      <button
        type="button"
        disabled={busy || !csrf || !status?.available || !status.fallback}
        onClick={() => void retry()}
      >
        {busy ? "正在安排补名…" : "补全结果名称"}
      </button>
    </section>
  );
}
