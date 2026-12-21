import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { GpuStatus } from "./GpuStatus";

const cached = {
  state: "cached",
  idle_seconds: 300,
  backends: [{ runtime: "comfy", state: "cached", owner: "ComfyUI" }],
  last_release: null,
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("distinguishes cached models, releases with CSRF, and shows confirmation", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) =>
    Response.json(
      init?.method === "POST"
        ? {
            ...cached,
            state: "idle",
            backends: [],
            last_release: { runtime: "comfy", state: "confirmed" },
          }
        : cached,
    ),
  );
  render(<GpuStatus csrf="csrf" />);
  await screen.findByText(/^GPU.*仅缓存$/);
  fireEvent.click(screen.getByRole("button", { name: "释放空闲资源" }));
  await screen.findByText("comfy：释放已确认");
  const call = fetch.mock.calls.find(([, init]) => init?.method === "POST");
  expect(call?.[0]).toBe("/api/gpu/release");
  expect(new Headers(call?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf");
});

it("does not offer to release running tasks", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ ...cached, state: "running" }));
  render(<GpuStatus csrf="csrf" />);
  await waitFor(() => expect(screen.getByRole("button", { name: "释放空闲资源" })).toBeDisabled());
  await screen.findByText(/先等待任务完成/);
});

it("shows failures and allows an explicit retry", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({
      ...cached,
      state: "release_failed",
      backends: [{ runtime: "comfy", state: "release_failed", error: "卸载超时" }],
    }),
  );
  render(<GpuStatus csrf="csrf" />);
  await screen.findByText(/卸载超时/);
  expect(screen.getByRole("button", { name: "重试释放" })).toBeEnabled();
});

it("aborts the outstanding status request on unmount", async () => {
  let signal: AbortSignal | null | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation((_url, init) => {
    signal = init?.signal;
    return new Promise(() => {});
  });
  const view = render(<GpuStatus csrf="csrf" />);
  view.unmount();
  expect(signal?.aborted).toBe(true);
});

it("ignores an older status response arriving after release confirmation", async () => {
  vi.useFakeTimers();
  let resolveOld!: (response: Response) => void;
  let gets = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) => {
    if (init?.method === "POST")
      return Response.json({
        ...cached,
        state: "idle",
        backends: [],
        last_release: { runtime: "comfy", state: "confirmed" },
      });
    gets += 1;
    if (gets === 1) return Response.json(cached);
    return new Promise<Response>((resolve) => {
      resolveOld = resolve;
    });
  });
  try {
    const { act } = await import("@testing-library/react");
    await act(async () => {
      render(<GpuStatus csrf="csrf" />);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "释放空闲资源" }));
    });
    expect(screen.getByText(/^GPU.*空闲$/)).toBeInTheDocument();
    await act(async () => {
      resolveOld(Response.json(cached));
    });
    expect(screen.getByText(/^GPU.*空闲$/)).toBeInTheDocument();
    expect(screen.getByText("comfy：释放已确认")).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

it("invalid status responses stay unknown without breaking the page", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ jobs: [] }));
  render(<GpuStatus csrf="csrf" />);
  await screen.findByText("GPU状态响应无效");
  expect(screen.getByText("GPU · 状态未知")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "释放空闲资源" })).toBeDisabled();
});

it("displays remote compute node label when present", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({ ...cached, state: "idle", label: "HomePC RTX 4090" }),
  );
  render(<GpuStatus csrf="csrf" />);
  await screen.findByText("算力节点：HomePC RTX 4090");
});
