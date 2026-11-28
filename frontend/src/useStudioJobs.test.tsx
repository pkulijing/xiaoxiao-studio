import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Job, Workflow } from "./api";
import { useStudioJobs } from "./useStudioJobs";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});
const job = (status: Job["status"]): Job => ({
  id: "tracked",
  workflow: "moss",
  status,
  prompt: "画面",
  seed: 1,
  created_at: "2026-01-01T00:00:00Z",
  error: null,
  inputs: [],
  outputs: [],
});

it("切换来源会清空历史快照与活动缓存，迟到旧响应不会混入", async () => {
  let finishOld: (response: Response) => void = () => {};
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = new URL(String(url), "http://test");
    if (path.pathname === "/api/jobs/active") return Response.json({ jobs: [] });
    if (path.searchParams.get("page") === "2")
      return new Promise<Response>((resolve) => {
        finishOld = resolve;
      });
    const origin = path.searchParams.get("origin") ?? "user";
    return Response.json({
      jobs: [{ ...job("completed"), id: origin, origin }],
      total: 20,
      page: 1,
      snapshot: 4,
    });
  });
  const { result, rerender } = renderHook(
    ({ origin }: { origin: "user" | "development" }) =>
      useStudioJobs(true, null, vi.fn(), vi.fn(), true, null, origin),
    { initialProps: { origin: "user" as "user" | "development" } },
  );
  await waitFor(() => expect(result.current.jobs[0]?.id).toBe("user"));
  act(() => result.current.setPage(2));
  await waitFor(() =>
    expect(api.mock.calls.some(([url]) => String(url).includes("page=2"))).toBe(true),
  );
  rerender({ origin: "development" });
  await waitFor(() => expect(result.current.jobs[0]?.id).toBe("development"));
  expect(result.current.page).toBe(1);
  expect(result.current.latestJob("user")).toBeUndefined();
  await act(async () =>
    finishOld(
      Response.json({
        jobs: [{ ...job("completed"), id: "old" }],
        total: 20,
        page: 2,
        snapshot: 4,
      }),
    ),
  );
  expect(result.current.jobs[0]?.id).toBe("development");
  expect(
    api.mock.calls.some(([url]) => String(url).includes("/jobs/active?origin=development")),
  ).toBe(true);
});

it("我的任务不吸收开发任务的轮询缓存或更新提示", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json(
      String(url).includes("/active")
        ? { jobs: [{ ...job("running"), origin: "development" }] }
        : { jobs: [], total: 0, page: 1, snapshot: 1 },
    ),
  );
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.jobs).toEqual([]);
  expect(result.current.latestJob("tracked")).toBeUndefined();
  expect(result.current.hasNew).toBe(false);
});

it("按功能分页，切换范围重置快照且迟到响应不能覆盖新范围", async () => {
  let finishOld: (response: Response) => void = () => {};
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = String(url);
    if (path === "/api/jobs/active") return Response.json({ jobs: [] });
    const params = new URL(path, "http://test").searchParams;
    const workflow = params.get("workflow");
    if (params.get("page") === "2")
      return new Promise<Response>((resolve) => {
        finishOld = resolve;
      });
    return Response.json({
      jobs: [{ ...job("completed"), id: workflow ?? "all", workflow: workflow ?? "moss" }],
      total: workflow === "moss" ? 20 : 1,
      page: 1,
      snapshot: 40,
    });
  });
  const confirmed = vi.fn();
  const changed = vi.fn();
  const { result, rerender } = renderHook(
    ({ workflow }: { workflow: Workflow | null }) =>
      useStudioJobs(true, null, confirmed, changed, true, workflow),
    { initialProps: { workflow: "moss" as Workflow | null } },
  );
  await waitFor(() => expect(result.current.jobs[0]?.id).toBe("moss"));
  act(() => result.current.setPage(2));
  await waitFor(() =>
    expect(
      fetch.mock.calls.some(
        ([url]) => String(url).includes("page=2") && String(url).includes("snapshot=40"),
      ),
    ).toBe(true),
  );
  rerender({ workflow: "voice_chat" });
  await waitFor(() => expect(result.current.jobs[0]?.id).toBe("voice_chat"));
  expect(result.current.page).toBe(1);
  expect(result.current.total).toBe(1);
  const voicePath = fetch.mock.calls
    .map(([url]) => String(url))
    .find((url) => url.includes("workflow=voice_chat"));
  expect(voicePath).not.toContain("snapshot=");
  await act(async () => {
    finishOld(Response.json({ jobs: [job("completed")], total: 20, page: 2, snapshot: 40 }));
  });
  expect(result.current.jobs[0]?.id).toBe("voice_chat");
  rerender({ workflow: null });
  await waitFor(() => expect(result.current.jobs[0]?.id).toBe("all"));
});

it("筛选历史时仍跟踪其他功能的活动任务和待确认提交，不串入卡片或更新提示", async () => {
  const active = { ...job("running"), id: "other" };
  const confirmed = vi.fn();
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json(
      url === "/api/jobs/active"
        ? { jobs: [active] }
        : {
            jobs: [{ ...job("completed"), id: "voice", workflow: "voice_chat" }],
            total: 1,
            page: 1,
            snapshot: 2,
          },
    ),
  );
  const { result } = renderHook(() =>
    useStudioJobs(true, "other", confirmed, vi.fn(), true, "voice_chat"),
  );
  await waitFor(() => expect(result.current.jobs[0]?.id).toBe("voice"));
  expect(confirmed).toHaveBeenCalledWith("other");
  expect(result.current.latestJob("other")?.status).toBe("running");
  expect(result.current.jobs).toHaveLength(1);
  expect(result.current.hasNew).toBe(false);
  expect(fetch.mock.calls.some(([url]) => url === "/api/jobs/active")).toBe(true);
});

it("生成结束后继续补查待命名结果，内容标题完成后停止补查", async () => {
  const timer = vi.spyOn(window, "setInterval");
  const file = {
    id: "output",
    name: "图片_H3生图_001.png",
    width: 32,
    height: 24,
    deleted: false,
    name_pending: true,
  };
  const initial = { ...job("completed"), outputs: [file] };
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json(
      url === "/api/jobs/active"
        ? { jobs: [] }
        : url === "/api/jobs/tracked"
          ? {
              ...initial,
              outputs: [{ ...file, name: "图片_H3生图_雨夜街景_001.png", name_pending: false }],
            }
          : { jobs: [initial], total: 1, page: 1, snapshot: 1 },
    ),
  );
  const { result, unmount } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  await waitFor(() => expect(result.current.latestJob("tracked")?.outputs.length).toBe(1));
  const poll = timer.mock.calls.find((call) => call[1] === 4000)?.[0] as () => Promise<void>;
  await act(async () => {
    await poll();
  });
  await waitFor(() =>
    expect(result.current.latestJob("tracked")?.outputs[0].name).toBe(
      "图片_H3生图_雨夜街景_001.png",
    ),
  );
  const before = api.mock.calls.filter(([url]) => url === "/api/jobs/tracked").length;
  await act(async () => {
    await poll();
  });
  expect(api.mock.calls.filter(([url]) => url === "/api/jobs/tracked")).toHaveLength(before);
  unmount();
});

it("polls live avatar chunks every second only while a session is active", async () => {
  const timer = vi.spyOn(window, "setInterval");
  const live = { ...job("running"), workflow: "live_avatar" as const };
  const fetch = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (url) =>
      Response.json(
        url === "/api/jobs/active"
          ? { jobs: [live] }
          : { jobs: [live], total: 1, page: 1, snapshot: 1 },
      ),
    );
  const { result, unmount } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  await waitFor(() => expect(result.current.latestJob("tracked")?.status).toBe("running"));
  const fast = timer.mock.calls.find((call) => call[1] === 1000)?.[0] as
    | (() => Promise<void>)
    | undefined;
  expect(fast).toBeDefined();
  const before = fetch.mock.calls.length;
  await act(async () => {
    await fast?.();
  });
  expect(fetch.mock.calls.length).toBeGreaterThan(before);
  act(() => result.current.updateJob({ ...live, status: "completed" }));
  const stopped = fetch.mock.calls.length;
  await act(async () => {
    await fast?.();
  });
  expect(fetch.mock.calls.length).toBe(stopped);
  unmount();
});

it("长视频新版本允许停止后继续，旧版本迟到终态不能覆盖新运行", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json(
      url === "/api/jobs/active" ? { jobs: [] } : { jobs: [], total: 0, page: 1, snapshot: 0 },
    ),
  );
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  await waitFor(() => expect(result.current.loading).toBe(false));
  const stopped = { ...job("failed"), workflow: "long_video" as const, revision: 0 };
  act(() => result.current.updateJob(stopped));
  act(() => result.current.updateJob({ ...stopped, status: "queued", revision: 1 }));
  expect(result.current.latestJob("tracked")?.status).toBe("queued");
  act(() => result.current.updateJob(stopped));
  expect(result.current.latestJob("tracked")?.status).toBe("queued");
  expect(result.current.latestJob("tracked")?.revision).toBe(1);
});
it("历史响应先吸收活动任务终态也会使资产失效", async () => {
  let resolveHistory: (response: Response) => void = () => {};
  const changed = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/jobs/active") return Response.json({ jobs: [job("running")] });
    if (url === "/api/jobs")
      return new Promise<Response>((resolve) => {
        resolveHistory = resolve;
      });
    throw new Error(String(url));
  });
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), changed, true));
  await waitFor(() => expect(result.current.latestJob("tracked")?.status).toBe("running"));
  await act(async () => {
    resolveHistory(
      Response.json({ jobs: [job("completed")], total: 1, page: 1, page_size: 12, snapshot: 1 }),
    );
  });
  expect(result.current.jobs[0]?.status).toBe("completed");
  expect(changed).toHaveBeenCalledOnce();
});
it("恢复语音后迟到的旧终态不能覆盖新连接及新图片", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({ jobs: [], total: 0, page: 1, snapshot: 0 }),
  );
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  await waitFor(() => expect(result.current.loading).toBe(false));
  const stopped = { ...job("completed"), workflow: "voice_chat" as const, chat_revision: 5 };
  act(() => result.current.updateJob(stopped));
  act(() => result.current.updateJob({ ...stopped, status: "running", chat_revision: 7 }));
  act(() => result.current.updateJob(stopped));
  expect(result.current.latestJob("tracked")?.status).toBe("running");
  expect(result.current.latestJob("tracked")?.chat_revision).toBe(7);
});
it("定时只查询活动任务，离开活动列表后按ID补查终态", async () => {
  const timer = vi.spyOn(window, "setInterval");
  let active = true;
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/jobs/active") return Response.json({ jobs: active ? [job("running")] : [] });
    if (url === "/api/jobs/tracked") return Response.json(job("completed"));
    if (url === "/api/jobs")
      return Response.json({
        jobs: [job("running")],
        total: 1,
        page: 1,
        page_size: 12,
        snapshot: 1,
      });
    throw new Error(String(url));
  });
  const changed = vi.fn();
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), changed, true));
  await waitFor(() => expect(result.current.jobs[0]?.status).toBe("running"));
  active = false;
  await act(async () => {
    await (timer.mock.calls[0][0] as () => Promise<void>)();
  });
  expect(result.current.jobs[0]?.status).toBe("completed");
  expect(changed).toHaveBeenCalledOnce();
  expect(fetch.mock.calls.filter(([url]) => url === "/api/jobs")).toHaveLength(1);
  expect(fetch.mock.calls.some(([url]) => url === "/api/files")).toBe(false);
});
it("翻页沿用快照，轮询不重复请求历史或改变页码", async () => {
  const timer = vi.spyOn(window, "setInterval");
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/jobs/active") return Response.json({ jobs: [] });
    return Response.json({
      jobs: [],
      total: 25,
      page: String(url).includes("page=2") ? 2 : 1,
      page_size: 12,
      snapshot: 25,
    });
  });
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  await waitFor(() => expect(result.current.total).toBe(25));
  act(() => result.current.setPage(2));
  await waitFor(() =>
    expect(
      fetch.mock.calls.some(([url]) => url === "/api/jobs?page=2&page_size=12&snapshot=25"),
    ).toBe(true),
  );
  const before = fetch.mock.calls.filter(([url]) => url !== "/api/jobs/active").length;
  await act(async () => {
    await (timer.mock.calls[0][0] as () => Promise<void>)();
    await (timer.mock.calls[0][0] as () => Promise<void>)();
  });
  expect(result.current.page).toBe(2);
  expect(fetch.mock.calls.filter(([url]) => url !== "/api/jobs/active")).toHaveLength(before);
});
it("待确认任务即使不在历史页也按ID核对，网络失败不会清除待确认状态", async () => {
  const timer = vi.spyOn(window, "setInterval");
  let offline = true;
  const confirmed = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/jobs/active") return Response.json({ jobs: [] });
    if (url === "/api/jobs/tracked") {
      if (offline) throw new TypeError("offline");
      return Response.json(job("completed"));
    }
    return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 0 });
  });
  renderHook(() => useStudioJobs(true, "tracked", confirmed, vi.fn(), true));
  await waitFor(() =>
    expect(globalThis.fetch).toHaveBeenCalledWith("/api/jobs/tracked", expect.anything()),
  );
  expect(confirmed).not.toHaveBeenCalled();
  offline = false;
  await act(async () => {
    await (timer.mock.calls[0][0] as () => Promise<void>)();
  });
  expect(confirmed).toHaveBeenCalledWith("tracked");
});
it("删除后迟到历史、活动和提交响应都不能复活作业", async () => {
  let complete: (value: Response) => void = () => {};
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/jobs/active") return Response.json({ jobs: [job("running")] });
    return new Promise<Response>((resolve) => {
      complete = resolve;
    });
  });
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  await waitFor(() => expect(result.current.latestJob("tracked")).toBeDefined());
  act(() => result.current.removeJobs(["tracked"]));
  await act(async () => {
    complete(Response.json({ jobs: [job("running")], total: 1, page: 1, snapshot: 1 }));
    result.current.updateJob(job("running"));
  });
  expect(result.current.jobs).toEqual([]);
  expect(result.current.isHidden("tracked")).toBe(true);
});
it("hidden 提交结果不进入历史且保持移除标记", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({ jobs: [], total: 0, snapshot: 0 }),
  );
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  act(() => result.current.updateJob({ ...job("running"), hidden: true }));
  expect(result.current.isHidden("tracked")).toBe(true);
});
it("图片删除同步所有历史缓存且迟到响应不能恢复文件", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({ jobs: [], total: 0, snapshot: 0 }),
  );
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), vi.fn(), true));
  const stale = {
    ...job("completed"),
    outputs: [{ id: "image", name: "图.png", width: 32, height: 32, deleted: false }],
  };
  act(() => result.current.updateJob(stale));
  act(() => result.current.markFilesDeleted(["image"]));
  expect(result.current.latestJob("tracked")?.outputs[0].deleted).toBe(true);
  act(() => result.current.updateJob(stale));
  expect(result.current.latestJob("tracked")?.outputs[0].deleted).toBe(true);
});

it.each(["moss", "h3_image", "z_image", "sensenova"] as const)(
  "聚合生图历史提示 %s 的新任务",
  async (workflow) => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
      Response.json(
        String(url).includes("/active")
          ? { jobs: [{ ...job("running"), workflow }] }
          : { jobs: [], total: 0, page: 1, snapshot: 1 },
      ),
    );
    const { result } = renderHook(() =>
      useStudioJobs(true, null, vi.fn(), vi.fn(), true, "image_generation"),
    );
    await waitFor(() => expect(result.current.loading).toBe(false));
    await waitFor(() => expect(result.current.latestJob("tracked")?.workflow).toBe(workflow));
    expect(result.current.hasNew).toBe(true);
  },
);

it("等待任务离开活动列表仍补查，转运行后继续轮询直到取消", async () => {
  const timer = vi.spyOn(window, "setInterval");
  let status: Job["status"] = "waiting";
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/jobs/active") return Response.json({ jobs: [] });
    if (url === "/api/jobs/tracked")
      return Response.json({ ...job(status), revision: status === "waiting" ? 1 : 2 });
    return Response.json({
      jobs: [{ ...job("waiting"), revision: 1 }],
      total: 1,
      page: 1,
      snapshot: 1,
    });
  });
  const changed = vi.fn();
  const { result } = renderHook(() => useStudioJobs(true, null, vi.fn(), changed, true));
  await waitFor(() => expect(result.current.jobs[0]?.status).toBe("waiting"));
  const poll = timer.mock.calls.find((call) => call[1] === 4000)?.[0] as () => Promise<void>;
  status = "running";
  await act(async () => {
    await poll();
  });
  expect(result.current.latestJob("tracked")?.status).toBe("running");
  expect(changed).not.toHaveBeenCalled();
  status = "cancelled";
  await act(async () => {
    await poll();
  });
  expect(result.current.latestJob("tracked")?.status).toBe("cancelled");
  expect(changed).toHaveBeenCalledTimes(1);
  const before = api.mock.calls.filter(([url]) => url === "/api/jobs/tracked").length;
  await act(async () => {
    await poll();
  });
  expect(api.mock.calls.filter(([url]) => url === "/api/jobs/tracked")).toHaveLength(before);
});
