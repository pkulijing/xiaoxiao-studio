import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type HistoryWorkflow, type Job, type OriginFilter, request } from "./api";

const activeStatuses = new Set(["waiting", "submitting", "queued", "running", "unknown"]);
type HistoryPage = { jobs: Job[]; total: number; page: number; snapshot: number };

export function useStudioJobs(
  authenticated: boolean,
  pendingId: string | null,
  onConfirmed: (id: string) => void,
  onFilesChanged: () => void,
  historyEnabled: boolean,
  workflow: HistoryWorkflow | null = null,
  origin: OriginFilter = "user",
) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const scope = `${workflow ?? "all"}:${origin}`;
  const [paging, setPaging] = useState({ scope, page: 1 });
  const page = paging.scope === scope ? paging.page : 1;
  const setPage = useCallback((page: number) => setPaging({ scope, page }), [scope]);
  const [loadedWorkflow, setLoadedWorkflow] = useState<HistoryWorkflow | null | undefined>(
    undefined,
  );
  const [total, setTotal] = useState(0);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [hasNew, setHasNew] = useState(false);
  const snapshot = useRef<number | null>(null);
  const snapshotWorkflow = useRef(workflow);
  const currentWorkflow = useRef(workflow);
  currentWorkflow.current = workflow;
  const currentOrigin = useRef(origin);
  currentOrigin.current = origin;
  const snapshotOrigin = useRef(origin);
  const [loadedOrigin, setLoadedOrigin] = useState<OriginFilter | undefined>(undefined);
  const tracked = useRef(new Set<string>());
  const updates = useRef(new Map<string, Job>());
  const hidden = useRef(new Set<string>());
  const deletedFiles = useRef(new Set<string>());
  const callbacks = useRef({ pendingId, onConfirmed, onFilesChanged });
  callbacks.current = { pendingId, onConfirmed, onFilesChanged };

  const rememberJob = useCallback((job: Job) => {
    if (currentOrigin.current !== "all" && (job.origin ?? "user") !== currentOrigin.current)
      return job;
    // 文件删除不可逆；迟到的历史、补查或提交响应不能恢复预览。
    job = {
      ...job,
      inputs: job.inputs.map((file) =>
        deletedFiles.current.has(file.id) ? { ...file, deleted: true } : file,
      ),
      outputs: job.outputs.map((file) =>
        deletedFiles.current.has(file.id) ? { ...file, deleted: true } : file,
      ),
    };
    if (job.hidden) hidden.current.add(job.id);
    if (hidden.current.has(job.id)) {
      tracked.current.delete(job.id);
      updates.current.delete(job.id);
      return { ...job, hidden: true };
    }
    const previous = updates.current.get(job.id);
    const revision = job.workflow === "voice_chat" ? (job.chat_revision ?? 0) : (job.revision ?? 0);
    const previousRevision =
      previous?.workflow === "voice_chat"
        ? (previous.chat_revision ?? 0)
        : (previous?.revision ?? 0);
    if (previous && revision < previousRevision) return previous;
    if (
      previous &&
      revision === previousRevision &&
      !activeStatuses.has(previous.status) &&
      activeStatuses.has(job.status)
    )
      return previous;
    if (previous?.status === "deleted" && job.status !== "deleted") return previous;
    updates.current.set(job.id, job);
    if (
      activeStatuses.has(job.status) ||
      job.outputs.some((file) => !file.deleted && file.name_pending)
    )
      tracked.current.add(job.id);
    else tracked.current.delete(job.id);
    if (!activeStatuses.has(job.status)) {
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
      setJobs((old) =>
        old
          .map((item) => (item.id === current.id ? current : item))
          .filter(
            (item) =>
              !item.hidden &&
              !hidden.current.has(item.id) &&
              (currentOrigin.current === "all" ||
                (item.origin ?? "user") === currentOrigin.current),
          ),
      );
    },
    [rememberJob],
  );
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const markFilesDeleted = useCallback((ids: string[]) => {
    for (const id of ids) deletedFiles.current.add(id);
    const mark = (job: Job): Job => ({
      ...job,
      inputs: job.inputs.map((file) =>
        deletedFiles.current.has(file.id) ? { ...file, deleted: true } : file,
      ),
      outputs: job.outputs.map((file) =>
        deletedFiles.current.has(file.id) ? { ...file, deleted: true } : file,
      ),
    });
    for (const [id, job] of updates.current) updates.current.set(id, mark(job));
    setJobs((old) => old.map(mark));
  }, []);
  const removeJobs = useCallback((ids: string[]) => {
    for (const id of ids) {
      hidden.current.add(id);
      tracked.current.delete(id);
      updates.current.delete(id);
    }
    setJobs((old) => old.filter((item) => !hidden.current.has(item.id)));
  }, []);
  const showLatest = useCallback(() => {
    snapshot.current = null;
    setHasNew(false);
    setPage(1);
    refresh();
  }, [refresh, setPage]);

  useEffect(() => {
    void revision;
    if (snapshotWorkflow.current !== workflow || snapshotOrigin.current !== origin) {
      if (snapshotOrigin.current !== origin) {
        tracked.current.clear();
        updates.current.clear();
        setJobs([]);
      }
      snapshot.current = null;
      snapshotWorkflow.current = workflow;
      snapshotOrigin.current = origin;
      setHasNew(false);
      setLoadedWorkflow(undefined);
      setLoadedOrigin(undefined);
      setPaging({ scope, page: 1 });
    }
    if (!authenticated || !historyEnabled) return;
    const controller = new AbortController();
    let live = true;
    setLoading(true);
    setError("");
    const params = new URLSearchParams({ page: String(page), page_size: "12" });
    if (workflow) params.set("workflow", workflow);
    if (origin !== "user") params.set("origin", origin);
    if (snapshot.current != null) params.set("snapshot", String(snapshot.current));
    const path =
      page === 1 && snapshot.current == null && !workflow && origin === "user"
        ? "/jobs"
        : `/jobs?${params}`;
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
        setJobs(
          result.jobs
            .map(rememberJob)
            .filter(
              (item) => !item.hidden && (origin === "all" || (item.origin ?? "user") === origin),
            ),
        );
        setLoadedWorkflow(workflow);
        setLoadedOrigin(origin);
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
  }, [
    authenticated,
    historyEnabled,
    page,
    revision,
    rememberJob,
    workflow,
    setPage,
    origin,
    scope,
  ]);

  useEffect(() => {
    if (!authenticated) {
      setJobs([]);
      tracked.current.clear();
      updates.current.clear();
      hidden.current.clear();
      deletedFiles.current.clear();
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
        const result = await request<{ jobs: Job[] }>(
          origin === "user" ? "/jobs/active" : `/jobs/active?origin=${origin}`,
          null,
          { signal },
        );
        if (!live || signal.aborted) return;
        setError("");
        const active = new Set(result.jobs.map((job) => job.id));
        for (const job of result.jobs) {
          if (origin !== "all" && (job.origin ?? "user") !== origin) continue;
          if (hidden.current.has(job.id) || job.hidden) continue;
          if (
            !updates.current.has(job.id) &&
            (!currentWorkflow.current ||
              currentWorkflow.current === job.workflow ||
              (currentWorkflow.current === "image_generation" &&
                ["moss", "h3_image", "z_image", "sensenova"].includes(job.workflow)))
          )
            setHasNew(true);
          updateJob(job);
          if (callbacks.current.pendingId === job.id) callbacks.current.onConfirmed(job.id);
        }
        const missing = new Set([...tracked.current].filter((id) => !active.has(id)));
        const pending = callbacks.current.pendingId;
        if (pending && !active.has(pending) && !hidden.current.has(pending)) missing.add(pending);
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
    const liveTimer = window.setInterval(() => {
      if (
        [...updates.current.values()].some(
          (job) => job.workflow === "live_avatar" && activeStatuses.has(job.status),
        )
      )
        return poll();
    }, 1000);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      live = false;
      controller?.abort();
      window.clearInterval(timer);
      window.clearInterval(liveTimer);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [authenticated, updateJob, origin]);

  return {
    jobs: loadedWorkflow === workflow && loadedOrigin === origin ? jobs : [],
    page,
    setPage,
    total: loadedWorkflow === workflow && loadedOrigin === origin ? total : 0,
    loading,
    error,
    hasNew,
    refresh,
    showLatest,
    updateJob,
    removeJobs,
    markFilesDeleted,
    isHidden: (id: string) => hidden.current.has(id),
    latestJob: (id: string) => updates.current.get(id),
  };
}
