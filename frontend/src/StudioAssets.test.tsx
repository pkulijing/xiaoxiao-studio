import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";

const image = {
  id: "original",
  name: "历史图片.png",
  width: 32,
  height: 32,
  deleted: false,
  media_type: "image/png",
};
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => vi.restoreAllMocks());
function api() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path.startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 0 });
    if (path.startsWith("/api/assets"))
      return Response.json({
        assets: [
          {
            ...image,
            source: "output",
            available: true,
            job_ids: [],
            can_delete: false,
            delete_reason: "请通过任务清理",
          },
        ],
        total: 1,
        page: 1,
        page_size: 24,
      });
    if (path === "/api/files/original/reuse") return Response.json(image);
    throw new Error(path);
  });
}
it("图片各类入口都可选择历史图片且只填回发起字段", async () => {
  api();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  for (const field of ["底图", "身份参考"]) {
    const buttons = screen.getAllByRole("button", { name: /从资产库选择/ });
    await userEvent.click(buttons[field === "底图" ? 0 : 1]);
    await screen.findByRole("dialog");
    await userEvent.click(await screen.findByRole("button", { name: /选择.*历史图片/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }
  expect(screen.getAllByRole("img")).toHaveLength(2);
  for (const workflow of ["图片编辑", "图生视频"]) {
    if (workflow === "图生视频")
      await userEvent.click(screen.getByRole("button", { name: "视频" }));
    await userEvent.click(screen.getByRole("button", { name: workflow }));
    if (workflow === "图片编辑")
      await userEvent.click(screen.getByRole("button", { name: "自定义编辑" }));
    await userEvent.click(
      screen.getByRole("button", {
        name: workflow === "图片编辑" ? "从资产库选择输入图片" : /从资产库选择/,
      }),
    );
    await userEvent.click(await screen.findByRole("button", { name: /选择.*历史图片/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("img", { name: "输入图片" })).toHaveAttribute(
      "src",
      "/api/files/original",
    );
  }
});
it("移除选择不删除原资产，资产库按需打开", async () => {
  localStorage.setItem("studio-selection", JSON.stringify({ target: image, reference: null }));
  const fetch = api();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "移除选择" }));
  expect(fetch.mock.calls.some(([url]) => String(url).endsWith("/delete"))).toBe(false);
  expect(fetch.mock.calls.some(([url]) => String(url).startsWith("/api/assets"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "资产库" }));
  await screen.findByText("历史图片.png");
  expect(fetch.mock.calls.some(([url]) => String(url).startsWith("/api/assets"))).toBe(true);
});
it("批量删除表单所选图片后清空字段并保留未删除的参考图", async () => {
  const reference = { ...image, id: "reference", name: "参考.png" };
  localStorage.setItem("studio-selection", JSON.stringify({ target: image, reference }));
  const mock = api();
  const fallback = mock.getMockImplementation();
  let removed = false;
  mock.mockImplementation(async (url, options) => {
    if (url === "/api/assets/delete") {
      removed = true;
      return Response.json({ results: [{ id: image.id, deleted: true, error: null }] });
    }
    if (String(url).startsWith("/api/assets?"))
      return Response.json({
        assets: removed
          ? []
          : [{ ...image, can_delete: true, available: true, source: "input", job_ids: [] }],
        total: removed ? 0 : 1,
        page: 1,
        page_size: 24,
      });
    if (fallback) return fallback(url, options);
    throw new Error(String(url));
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "资产库" }));
  await userEvent.click(await screen.findByRole("checkbox", { name: "勾选 历史图片.png" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选图片（1）" }));
  await screen.findByText("没有符合条件的资产");
  await userEvent.click(screen.getByRole("button", { name: "图片" }));
  expect(screen.queryByRole("img", { name: "底图" })).not.toBeInTheDocument();
  expect(screen.getByRole("img", { name: "身份参考" })).toHaveAttribute(
    "src",
    "/api/files/reference",
  );
});
it("删除非当前历史页关联作业的输出后清除缓存预览与复用入口", async () => {
  const job = {
    id: "old-job",
    workflow: "moss",
    status: "completed",
    prompt: "旧页作品",
    seed: 1,
    created_at: "2026-01-01",
    error: null,
    inputs: [],
    outputs: [image],
  };
  let removed = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (url === "/api/jobs/old-job") return Response.json(job);
    if (String(url).startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 13, page: 1, page_size: 12, snapshot: 13 });
    if (url === "/api/assets/delete") {
      removed = true;
      return Response.json({ results: [{ id: image.id, deleted: true, error: null }] });
    }
    if (String(url).startsWith("/api/assets?"))
      return Response.json({
        assets: removed
          ? []
          : [{ ...image, can_delete: true, available: true, source: "output", job_ids: [job.id] }],
        total: removed ? 0 : 1,
        page: 1,
        page_size: 24,
      });
    throw new Error(String(url));
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "资产库" }));
  const history = document.getElementById("history");
  if (history) history.scrollIntoView = vi.fn();
  await userEvent.click(await screen.findByRole("button", { name: "查看任务 old-job" }));
  expect(await screen.findByRole("img", { name: "旧页作品" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "资产库" }));
  await userEvent.click(await screen.findByRole("checkbox", { name: "勾选 历史图片.png" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选图片（1）" }));
  await screen.findByText("没有符合条件的资产");
  expect(screen.queryByRole("img", { name: "旧页作品" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "下载图片 ↓" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "用于图片编辑 →" })).not.toBeInTheDocument();
  expect(screen.getByText(/部分作品图片或视频已删除/)).toBeInTheDocument();
  expect(screen.getByText("旧页作品")).toBeInTheDocument();
  expect(
    screen.getByRole("checkbox", { name: "勾选作业 old-job", hidden: true }),
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "图片" }));
  expect(screen.queryByText("旧页作品")).not.toBeInTheDocument();
  await screen.findByText("这个功能还没有历史工作。");
});
it("批量删除尚未返回就离开资产页，迟到成功仍清除表单引用", async () => {
  localStorage.setItem("studio-selection", JSON.stringify({ target: image, reference: null }));
  const mock = api();
  const fallback = mock.getMockImplementation();
  let complete: (value: Response) => void = () => {};
  mock.mockImplementation(async (url, options) => {
    if (url === "/api/assets/delete")
      return new Promise<Response>((resolve) => {
        complete = resolve;
      });
    if (String(url).startsWith("/api/assets?"))
      return Response.json({
        assets: [{ ...image, can_delete: true, available: true, source: "input", job_ids: [] }],
        total: 1,
        page: 1,
        page_size: 24,
      });
    if (fallback) return fallback(url, options);
    throw new Error(String(url));
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "资产库" }));
  await userEvent.click(await screen.findByRole("button", { name: "全选当前页图片" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选图片（1）" }));
  await userEvent.click(screen.getByRole("button", { name: "图片" }));
  expect(screen.getByRole("img", { name: "底图" })).toBeInTheDocument();
  complete(Response.json({ results: [{ id: image.id, deleted: true, error: null }] }));
  await waitFor(() => expect(screen.queryByRole("img", { name: "底图" })).not.toBeInTheDocument());
});
it("旧登录会话的迟到删除不清空新会话选择", async () => {
  localStorage.setItem("studio-selection", JSON.stringify({ target: image, reference: null }));
  let complete: (value: Response) => void = () => {};
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/session" || url === "/api/login")
      return Response.json({
        authenticated: true,
        csrf_token: url === "/api/login" ? "new-csrf" : "csrf",
      });
    if (url === "/api/logout") return Response.json({ authenticated: false, csrf_token: null });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (String(url).startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 0 });
    if (url === "/api/files") return Response.json({ ...image, id: "new-image" });
    if (url === "/api/assets/delete")
      return new Promise<Response>((resolve) => {
        complete = resolve;
      });
    if (String(url).startsWith("/api/assets?"))
      return Response.json({
        assets: [{ ...image, can_delete: true, available: true, source: "input", job_ids: [] }],
        total: 1,
        page: 1,
        page_size: 24,
      });
    throw new Error(String(url));
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "资产库" }));
  await userEvent.click(await screen.findByRole("button", { name: "全选当前页图片" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选图片（1）" }));
  await userEvent.click(screen.getByRole("button", { name: "退出登录" }));
  await userEvent.type(await screen.findByLabelText("访问口令"), "password");
  await userEvent.click(screen.getByRole("button", { name: "进入画室" }));
  await screen.findByRole("button", { name: "开始换头" });
  await userEvent.upload(
    document.getElementById("target") as HTMLInputElement,
    new File(["png"], "new.png", { type: "image/png" }),
  );
  await screen.findByRole("img", { name: "底图" });
  await act(async () => {
    complete(Response.json({ results: [{ id: image.id, deleted: true, error: null }] }));
  });
  expect(screen.getByRole("img", { name: "底图" })).toHaveAttribute("src", "/api/files/new-image");
});
it("会话过期重登后旧删除成功仍清除保留的同一图片引用", async () => {
  localStorage.setItem("studio-selection", JSON.stringify({ target: image, reference: null }));
  let complete: (value: Response) => void = () => {};
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/session" || url === "/api/login")
      return Response.json({
        authenticated: true,
        csrf_token: url === "/api/login" ? "new-csrf" : "csrf",
      });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (String(url).startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 0 });
    if (url === "/api/assets/delete")
      return new Promise<Response>((resolve) => {
        complete = resolve;
      });
    if (String(url).startsWith("/api/assets?"))
      return Response.json({
        assets: [{ ...image, can_delete: true, available: true, source: "input", job_ids: [] }],
        total: 1,
        page: 1,
        page_size: 24,
      });
    throw new Error(String(url));
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "资产库" }));
  await userEvent.click(await screen.findByRole("button", { name: "全选当前页图片" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选图片（1）" }));
  act(() => window.dispatchEvent(new Event("studio-auth-required")));
  await userEvent.type(await screen.findByLabelText("访问口令"), "password");
  await userEvent.click(screen.getByRole("button", { name: "进入画室" }));
  await userEvent.click(await screen.findByRole("button", { name: "图片" }));
  expect(screen.getByRole("img", { name: "底图" })).toBeInTheDocument();
  await act(async () => {
    complete(Response.json({ results: [{ id: image.id, deleted: true, error: null }] }));
  });
  expect(screen.queryByRole("img", { name: "底图" })).not.toBeInTheDocument();
});
