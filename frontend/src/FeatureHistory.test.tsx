import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import type { Job, Workflow } from "./api";

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function mockHistory() {
  const workflows: Workflow[] = ["moss", "i2i", "tts", "voice_convert", "voice_chat"];
  const jobs = workflows.map(
    (workflow): Job => ({
      id: workflow,
      workflow,
      status: "completed",
      prompt: `历史-${workflow}`,
      seed: 1,
      created_at: "2026-11-17T00:00:00Z",
      error: null,
      inputs: [],
      outputs:
        workflow === "moss"
          ? [{ id: "picture", name: "图片.png", width: 32, height: 32, deleted: false }]
          : [],
    }),
  );
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = new URL(String(url), "http://test");
    if (path.pathname === "/api/session")
      return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path.pathname === "/api/health") return Response.json({ comfy_available: true });
    if (path.pathname === "/api/audio/models") return Response.json({ models: [] });
    if (path.pathname === "/api/jobs/active") return Response.json({ jobs: [] });
    if (path.pathname === "/api/jobs") {
      const workflow = path.searchParams.get("workflow");
      const filtered = jobs.filter((job) => !workflow || job.workflow === workflow);
      return Response.json({ jobs: filtered, total: filtered.length, page: 1, snapshot: 5 });
    }
    if (path.pathname === "/api/files/picture/reuse")
      return Response.json({
        id: "reused",
        name: "图片.png",
        width: 32,
        height: 32,
        deleted: false,
      });
    return Response.json({ detail: "not found" }, { status: 404 });
  });
}

it("各功能只展示自己的历史，全部工作汇总所有功能并清除跨范围勾选", async () => {
  const api = mockHistory();
  render(<App />);
  expect(await screen.findByText("历史-moss")).toBeVisible();
  expect(screen.queryByText("历史-voice_chat")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: "勾选作业 moss" }));
  await userEvent.click(screen.getByRole("button", { name: "语音" }));
  expect(await screen.findByText("历史-tts")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  expect(await screen.findByText("历史-voice_convert")).toBeVisible();
  expect(screen.queryByText("历史-tts")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "语音通话" }));
  expect(await screen.findByText("历史-voice_chat")).toBeVisible();
  expect(screen.queryByText("历史-voice_convert")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "查看全部工作 →" }));
  const all = await screen.findByRole("region", { name: "全部工作" });
  await waitFor(() => expect(within(all).getAllByRole("article")).toHaveLength(5));
  expect(screen.queryByRole("button", { name: "开始语音通话" })).not.toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "勾选作业 moss" })).not.toBeChecked();
  expect(screen.getByText("第 1 / 1 页 · 共 5 条")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "语音" }));
  expect(await screen.findByText("历史-voice_chat")).toBeVisible();
  expect(screen.queryByText("历史-moss")).not.toBeInTheDocument();
  const requested = api.mock.calls.map(([url]) => String(url));
  for (const workflow of ["moss", "tts", "voice_convert", "voice_chat"])
    expect(requested.some((path) => path.includes(`workflow=${workflow}`))).toBe(true);
});

it("参考资料与创作历史隔离，返回全部工作时保留主站功能", async () => {
  const api = mockHistory();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (String(url) === "/api/quark")
      return Response.json({ installed: true, tasks: [], sources: [], files: [] });
    return fallback?.(url, options) as Promise<Response>;
  });
  render(<App />);
  expect(await screen.findByText("历史-moss")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "参考资料" }));
  expect(await screen.findByRole("heading", { name: "参考资料" })).toBeVisible();
  expect(screen.queryByRole("region", { name: "MOSS 生图的历史工作" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "优化 Prompt" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "全部工作" }));
  const all = await screen.findByRole("region", { name: "全部工作" });
  await waitFor(() => expect(within(all).getAllByRole("article")).toHaveLength(5));
  expect(screen.queryByRole("heading", { name: "参考资料" })).not.toBeInTheDocument();
});

it("从全部工作复用图片返回对应创作功能并显示该功能历史", async () => {
  mockHistory();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "全部工作" }));
  await userEvent.click(await screen.findByRole("button", { name: "用于图片编辑 →" }));
  expect(screen.getByRole("button", { name: "图片" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "开始编辑" })).toBeVisible();
  expect(await screen.findByText("历史-i2i")).toBeVisible();
  expect(screen.queryByText("历史-moss")).not.toBeInTheDocument();
});
