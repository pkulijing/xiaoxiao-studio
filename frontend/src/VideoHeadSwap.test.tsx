import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import { Assets } from "./Assets";

const image = {
  id: "portrait",
  name: "portrait.png",
  width: 768,
  height: 1024,
  deleted: false,
  media_type: "image/png",
};
const video = { ...image, id: "clip", name: "clip.mp4", media_type: "video/mp4", duration: 2.33 };
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => vi.restoreAllMocks());
function mockApi() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path === "/api/files") {
      const file = (options?.body as FormData).get("file") as File;
      return Response.json(file.name.endsWith(".mp4") ? video : image);
    }
    if (path === "/api/files/clip/reuse?media_type=video") return Response.json(video);
    if (path.startsWith("/api/assets"))
      return Response.json({
        assets: [{ ...video, available: true, source: "output", job_ids: [], can_delete: false }],
        total: 1,
        page: 1,
        page_size: 24,
      });
    if (path === "/api/jobs" && options?.method === "POST")
      return Response.json({
        ...JSON.parse(String(options.body)),
        status: "queued",
        inputs: [video, image],
        outputs: [],
        created_at: "2026-01-01",
        error: null,
      });
    if (path.startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 0 });
    throw new Error(path);
  });
}
it("上传视频和参考图即可提交，直接参考图片且图片输入隔离", async () => {
  localStorage.setItem("studio-selection", JSON.stringify({ target: image, reference: null }));
  const fetch = mockApi();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "视频" }));
  await userEvent.click(await screen.findByRole("button", { name: "视频换头" }));
  expect(screen.getByRole("button", { name: "开始视频换头" })).toBeDisabled();
  await userEvent.upload(
    document.getElementById("target") as HTMLInputElement,
    new File(["video"], "clip.mp4", { type: "video/mp4" }),
  );
  expect(await screen.findByLabelText("原视频预览")).toHaveAttribute("src", "/api/files/clip");
  await userEvent.upload(
    document.getElementById("reference") as HTMLInputElement,
    new File(["image"], "portrait.png", { type: "image/png" }),
  );
  expect(screen.getByRole("button", { name: "开始视频换头" })).toBeEnabled();
  expect(screen.getByText("高级设置").closest("details")).not.toHaveAttribute("open");
  expect(screen.getByLabelText("外貌补充（可选）")).not.toBeRequired();
  expect(screen.queryByLabelText("视频长度")).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/快速模式/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "开始视频换头" }));
  await waitFor(() =>
    expect(
      fetch.mock.calls.some(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
    ).toBe(true),
  );
  const call = fetch.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    workflow: "video_head_swap",
    target_id: "clip",
    reference_id: "portrait",
    prompt: "",
    fast: false,
  });
  expect(JSON.parse(String(call?.[1]?.body))).not.toHaveProperty("seconds");
  await userEvent.click(screen.getByRole("button", { name: "图片" }));
  await userEvent.click(screen.getByRole("button", { name: "图片编辑" }));
  expect(screen.getByRole("img", { name: "输入图片" })).toHaveAttribute(
    "src",
    "/api/files/portrait",
  );
});
it("视频选择器固定视频类型并复用原 ID", async () => {
  const fetch = mockApi();
  const select = vi.fn();
  render(<Assets csrf="csrf" selectionType="video" onSelect={select} />);
  await userEvent.click(await screen.findByRole("button", { name: "选择 clip.mp4" }));
  expect(fetch.mock.calls.some(([url]) => String(url).includes("media_type=video"))).toBe(true);
  expect(select).toHaveBeenCalledWith(video);
});
it("视频草稿恢复且切回图片不串用视频", async () => {
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({
      workflow: "video_head_swap",
      prompt: "老人",
      seed: "42",
      aspect: "portrait",
      fast: true,
      seconds: 5,
    }),
  );
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({ target: null, reference: image, videoTarget: video }),
  );
  mockApi();
  render(<App />);
  expect(await screen.findByLabelText("原视频预览")).toHaveAttribute("src", "/api/files/clip");
  expect(screen.getByRole("button", { name: "开始视频换头" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "图生视频" }));
  expect(screen.getByRole("button", { name: "生成视频" })).toBeDisabled();
  expect(screen.queryByRole("img", { name: "输入图片" })).not.toBeInTheDocument();
});

it("视频上传拒绝错误类型和超限文件，服务器探测错误可见", async () => {
  const fetch = mockApi();
  const fallback = fetch.getMockImplementation();
  fetch.mockImplementation(async (url, options) => {
    if (url === "/api/files")
      return Response.json({ detail: "视频时长必须为 2～8 秒" }, { status: 400 });
    if (fallback) return fallback(url, options);
    throw new Error(String(url));
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "视频" }));
  await userEvent.click(await screen.findByRole("button", { name: "视频换头" }));
  const input = document.getElementById("target") as HTMLInputElement;
  fireEvent.change(input, {
    target: { files: [new File(["img"], "image.png", { type: "image/png" })] },
  });
  expect(await screen.findByRole("alert")).toHaveTextContent("请上传 MP4");
  const oversized = new File(["x"], "big.mp4", { type: "video/mp4" });
  Object.defineProperty(oversized, "size", { value: 20 * 1024 * 1024 + 1 });
  fireEvent.change(input, { target: { files: [oversized] } });
  expect(await screen.findByRole("alert")).toHaveTextContent("视频不能超过 20 MiB");
  fireEvent.change(input, {
    target: { files: [new File(["bad"], "bad.mp4", { type: "video/mp4" })] },
  });
  expect(await screen.findByRole("alert")).toHaveTextContent("视频时长必须为 2～8 秒");
  expect(screen.getByRole("button", { name: "开始视频换头" })).toBeDisabled();
});
it("历史视频可直接选作换头原片且保留原 ID", async () => {
  const fetch = mockApi();
  const fallback = fetch.getMockImplementation();
  fetch.mockImplementation(async (url, options) => {
    if (String(url).startsWith("/api/jobs"))
      return Response.json({
        jobs: [
          {
            id: "completed",
            workflow: "i2v",
            prompt: "走动",
            status: "completed",
            outputs: [video],
            inputs: [],
            seed: 1,
            created_at: "2026-01-01",
            error: null,
          },
        ],
        total: 1,
        page: 1,
        page_size: 12,
        snapshot: 1,
      });
    if (fallback) return fallback(url, options);
    throw new Error(String(url));
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "用于视频换头 →" }));
  expect(await screen.findByLabelText("原视频预览")).toHaveAttribute("src", "/api/files/clip");
  expect(screen.getByRole("button", { name: "视频换头" })).toHaveAttribute("aria-pressed", "true");
  expect(fetch.mock.calls.some(([url]) => url === "/api/files/clip/reuse?media_type=video")).toBe(
    true,
  );
  expect(screen.getByRole("link", { name: "下载视频 ↓" })).toHaveAttribute(
    "href",
    "/api/files/clip?download=true",
  );
});

function restoreHeadDraft(extra: Record<string, unknown> = {}) {
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({
      workflow: "video_head_swap",
      prompt: "图片编辑的描述",
      seed: "42",
      aspect: "portrait",
      fast: true,
      seconds: 5,
      ...extra,
    }),
  );
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({ target: null, reference: image, videoTarget: video }),
  );
}
it("外貌覆盖独立恢复，切换工作流不会混入画面描述", async () => {
  restoreHeadDraft({ headSwapDescription: "白发老人" });
  mockApi();
  render(<App />);
  await screen.findByLabelText("原视频预览");
  await userEvent.click(screen.getByText("高级设置"));
  expect(screen.getByLabelText("外貌补充（可选）")).toHaveValue("白发老人");
  await userEvent.clear(screen.getByLabelText("外貌补充（可选）"));
  await userEvent.type(screen.getByLabelText("外貌补充（可选）"), "红发女子");
  await userEvent.click(screen.getByRole("button", { name: "图片" }));
  await userEvent.click(screen.getByRole("button", { name: "图片编辑" }));
  expect(screen.getByPlaceholderText("例如：把背景改成雨后的山林，保留人物动作…")).toHaveValue(
    "图片编辑的描述",
  );
  expect(JSON.parse(localStorage.getItem("studio-draft") || "null")).toMatchObject({
    prompt: "图片编辑的描述",
    headSwapDescription: "红发女子",
  });
});
it("旧共享描述不作为换头覆盖，手动覆盖可提交", async () => {
  restoreHeadDraft();
  const fetch = mockApi();
  render(<App />);
  await screen.findByLabelText("原视频预览");
  await userEvent.click(screen.getByText("高级设置"));
  expect(screen.getByLabelText("外貌补充（可选）")).toHaveValue("");
  await userEvent.type(screen.getByLabelText("外貌补充（可选）"), "  白发老人  ");
  await userEvent.click(screen.getByRole("button", { name: "开始视频换头" }));
  await waitFor(() =>
    expect(
      fetch.mock.calls.some(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
    ).toBe(true),
  );
  const call = fetch.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({ prompt: "白发老人" });
});
it("上传新的参考图清空外貌覆盖", async () => {
  restoreHeadDraft({ headSwapDescription: "白发老人" });
  mockApi();
  render(<App />);
  await screen.findByLabelText("原视频预览");
  await userEvent.upload(
    document.getElementById("reference") as HTMLInputElement,
    new File(["image"], "new.png", { type: "image/png" }),
  );
  await userEvent.click(screen.getByText("高级设置"));
  expect(screen.getByLabelText("外貌补充（可选）")).toHaveValue("");
});
it("未知提交重试保留原外貌参数，不使用当前草稿", async () => {
  restoreHeadDraft({ headSwapDescription: "新草稿女子" });
  const payload = {
    id: "original",
    workflow: "video_head_swap",
    prompt: "原任务老人",
    seed: 44,
    aspect: "portrait",
    target_id: "clip",
    reference_id: "portrait",
    fast: false,
  };
  localStorage.setItem("studio-pending", JSON.stringify({ id: payload.id, payload }));
  const fetch = mockApi();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "重试原任务" }));
  await waitFor(() =>
    expect(
      fetch.mock.calls.some(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
    ).toBe(true),
  );
  const call = fetch.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toEqual(payload);
});

it("从资产库更换参考图也清空覆盖", async () => {
  restoreHeadDraft({ headSwapDescription: "白发老人" });
  const fetch = mockApi();
  const fallback = fetch.getMockImplementation();
  fetch.mockImplementation(async (url, options) => {
    if (String(url).startsWith("/api/assets"))
      return Response.json({
        assets: [{ ...image, available: true, source: "input", job_ids: [], can_delete: false }],
        total: 1,
        page: 1,
        page_size: 24,
      });
    if (String(url) === "/api/files/portrait/reuse") return Response.json(image);
    if (fallback) return fallback(url, options);
    throw new Error(String(url));
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "从资产库选择参考人像" }));
  await userEvent.click(await screen.findByRole("button", { name: "选择 portrait.png" }));
  await userEvent.click(screen.getByText("高级设置"));
  expect(screen.getByLabelText("外貌补充（可选）")).toHaveValue("");
});
