import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type Job, request } from "./api";

const activeStatuses = new Set(["submitting", "queued", "running", "unknown"]);
type HistoryPage = { jobs: Job[]; total: number; page: number; snapshot: number };

export function useStudioJobs(
  authenticated: boolean,
  pendingId: string | null,
  onConfirmed: (id: string) => void,
  onFilesChanged: () => void,
  historyEnabled: boolean,
) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [hasNew, setHasNew] = useState(false);
  const snapshot = useRef<number | null>(null);
  const tracked = useRef(new Set<string>());
  const updates = useRef(new Map<string, Job>());
  const callbacks = useRef({ pendingId, onConfirmed, onFilesChanged });
  callbacks.current = { pendingId, onConfirmed, onFilesChanged };

  const rememberJob = useCallback((job: Job) => {
    const previous = updates.current.get(job.id);
    if (previous && !activeStatuses.has(previous.status) && activeStatuses.has(job.status))
      return previous;
    if (previous?.status === "deleted" && job.status !== "deleted") return previous;
    updates.current.set(job.id, job);
    if (activeStatuses.has(job.status)) tracked.current.add(job.id);
    else {
      tracked.current.delete(job.id);
      if (
        (previous && activeStatuses.has(previous.status)) ||
        (!previous && callbacks.current.pendingId === job.id)
      )
        callbacks.current.onFilesChanged();
    }
    return job;
  }, []);
  const updateJob = useCallback(
    (job: Job) => {
      const current = rememberJob(job);
      setJobs((old) => old.map((item) => (item.id === current.id ? current : item)));
    },
    [rememberJob],
  );
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const showLatest = useCallback(() => {
    snapshot.current = null;
    setHasNew(false);
    setPage(1);
    refresh();
  }, [refresh]);

  useEffect(() => {
    void revision;
    if (!authenticated || !historyEnabled) return;
    const controller = new AbortController();
    let live = true;
    setLoading(true);
    setError("");
    const params = new URLSearchParams({ page: String(page), page_size: "12" });
    if (snapshot.current != null) params.set("snapshot", String(snapshot.current));
    const path = page === 1 && snapshot.current == null ? "/jobs" : `/jobs?${params}`;
    void request<HistoryPage>(path, null, { signal: controller.signal })
      .then((result) => {
        if (!live) return;
        snapshot.current = result.snapshot;
        const last = Math.max(1, Math.ceil(result.total / 12));
        if (page > last) {
          setPage(last);
          return;
        }
        setTotal(result.total);
        setJobs(result.jobs.map(rememberJob));
      })
      .catch((cause) => {
        if (live) setError(cause instanceof Error ? cause.message : "历史加载失败");
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
      controller.abort();
    };
  }, [authenticated, historyEnabled, page, revision, rememberJob]);

  useEffect(() => {
    if (!authenticated) {
      setJobs([]);
      tracked.current.clear();
      updates.current.clear();
      snapshot.current = null;
      return;
    }
    let live = true;
    let running = false;
    let controller: AbortController | null = null;
    const poll = async () => {
      if (!live || running || document.visibilityState === "hidden") return;
      running = true;
      controller = new AbortController();
      const signal = controller.signal;
      try {
        const result = await request<{ jobs: Job[] }>("/jobs/active", null, { signal });
        if (!live || signal.aborted) return;
        setError("");
        const active = new Set(result.jobs.map((job) => job.id));
        for (const job of result.jobs) {
          if (!updates.current.has(job.id)) setHasNew(true);
          updateJob(job);
          if (callbacks.current.pendingId === job.id) callbacks.current.onConfirmed(job.id);
        }
        const missing = new Set([...tracked.current].filter((id) => !active.has(id)));
        const pending = callbacks.current.pendingId;
        if (pending && !active.has(pending)) missing.add(pending);
        await Promise.all(
          [...missing].map(async (id) => {
            try {
              const job = await request<Job>(`/jobs/${id}`, null, { signal });
              if (!live || signal.aborted) return;
              updateJob(job);
              if (callbacks.current.pendingId === id) callbacks.current.onConfirmed(id);
            } catch (cause) {
              // 404 只说明任务尚未登记，不能撤销待确认提交。
              if (live && !signal.aborted && !(cause instanceof ApiError && cause.status === 404))
                setError(cause instanceof Error ? cause.message : "任务状态核对失败");
            }
          }),
        );
      } catch (cause) {
        if (live && !signal.aborted)
          setError(cause instanceof Error ? cause.message : "任务状态更新失败");
      } finally {
        running = false;
      }
    };
    const visibility = () => {
      if (document.visibilityState === "hidden") controller?.abort();
      else void poll();
    };
    void poll();
    const timer = window.setInterval(poll, 4000);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      live = false;
      controller?.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [authenticated, updateJob]);

  return {
    jobs,
    page,
    setPage,
    total,
    loading,
    error,
    hasNew,
    refresh,
    showLatest,
    updateJob,
    latestJob: (id: string) => updates.current.get(id),
  };
}
