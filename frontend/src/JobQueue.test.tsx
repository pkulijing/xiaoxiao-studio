import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import type { Job } from "./api";

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => vi.restoreAllMocks());

function mockQueue() {
  const jobs: Job[] = [];
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path === "/api/jobs" && options?.method === "POST") {
      const job: Job = {
        ...JSON.parse(String(options.body)),
        status: "waiting",
        queue_position: jobs.length + 1,
        waiting_reason: "正在等待当前换头任务完成",
        created_at: "2026-11-29",
        inputs: [],
        outputs: [],
        error: null,
      };
      jobs.unshift(job);
      return Response.json(job);
    }
    const cancellation = jobs.find((job) => path === `/api/jobs/${job.id}/cancel`);
    if (cancellation && options?.method === "POST") {
      cancellation.status = "cancelled";
      cancellation.revision = 2;
      return Response.json(cancellation);
    }
    if (path === "/api/jobs/active")
      return Response.json({ jobs: jobs.filter((job) => job.status === "waiting") });
    if (path === "/api/jobs" || path.startsWith("/api/jobs?"))
      return Response.json({ jobs, total: jobs.length, page: 1, snapshot: jobs.length });
    if (path.startsWith("/api/assets")) return Response.json({ assets: [], total: 0 });
    return Response.json({ detail: "任务不存在" }, { status: 404 });
  });
  return { api, jobs };
}

it("连续提交保存两条等待任务，当前位置提示入队并可取消其中一条", async () => {
  const { api, jobs } = mockQueue();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片生图" }));
  fireEvent.change(screen.getByLabelText("画面描述"), { target: { value: "第一张图片" } });
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  expect(
    await screen.findByText("任务已加入队列，等待执行（第 1 位）。锁屏或关闭页面后可回来查看。"),
  ).toHaveClass("submission-feedback");
  expect(await screen.findByText("等待执行 · 队列第 1 位")).toBeInTheDocument();
  expect(screen.getByText("正在等待当前换头任务完成")).toBeInTheDocument();
  expect(localStorage.getItem("studio-pending")).toBeNull();
  fireEvent.change(screen.getByLabelText("画面描述"), { target: { value: "第二张图片" } });
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await waitFor(() => expect(screen.getAllByRole("button", { name: "取消等待" })).toHaveLength(2));
  expect(jobs).toHaveLength(2);
  expect(new Set(jobs.map((job) => job.id)).size).toBe(2);
  await userEvent.click(screen.getAllByRole("button", { name: "取消等待" })[0]);
  expect(await screen.findByText("已取消")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "取消等待" })).toHaveLength(1);
  const cancellation = api.mock.calls.find(([url]) => String(url).endsWith("/cancel"));
  expect(cancellation?.[1]).toMatchObject({ method: "POST", body: "{}" });
  expect(new Headers(cancellation?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf");
});

it.each(["long_video", "video_head_swap", "video_motion_transfer"] as const)(
  "等待中的 %s 不显示分段运行或停止操作",
  async (workflow) => {
    const { jobs } = mockQueue();
    jobs.push({
      id: "long",
      workflow,
      status: "waiting",
      prompt: "风景",
      seed: 42,
      created_at: "2026-11-29",
      error: null,
      inputs: [],
      outputs: [],
      queue_position: 1,
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "视频" }));
    await userEvent.click(
      screen.getByRole("button", {
        name:
          workflow === "long_video"
            ? "分段长视频"
            : workflow === "video_head_swap"
              ? "视频换头"
              : "动作迁移",
      }),
    );
    expect(await screen.findByRole("button", { name: "取消等待" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "分段进度" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "换头分段进度" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "动作迁移分段进度" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "完成当前段后停止" })).not.toBeInTheDocument();
  },
);
