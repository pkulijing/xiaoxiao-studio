import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import type { Job } from "./api";

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it("四区导航共享语音任务历史，音频可播放下载，切换保留独立草稿", async () => {
  const jobs: Job[] = [];
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, opts) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path === "/api/audio/models")
      return Response.json({
        models: [
          {
            id: "ming3",
            label: "Ming",
            workflow: "tts",
            available: true,
            capabilities: { voice_design: true },
          },
        ],
      });
    if (path === "/api/jobs" && opts?.method === "POST") {
      const payload = JSON.parse(String(opts.body));
      const job = {
        ...payload,
        status: "completed",
        inputs: [],
        outputs: [
          {
            id: "audio-result",
            name: "result.wav",
            media_type: "audio/wav",
            deleted: false,
            width: 0,
            height: 0,
          },
        ],
        error: null,
        created_at: "2026-11-08T00:00:00Z",
      } as Job;
      jobs.unshift(job);
      return Response.json(job);
    }
    if (path === "/api/jobs/active") return Response.json({ jobs: [] });
    if (path.startsWith("/api/jobs"))
      return Response.json({ jobs, total: jobs.length, page: 1, page_size: 12, snapshot: 1 });
    throw new Error(path);
  });
  render(<App />);
  await screen.findByRole("button", { name: "语音" });
  for (const name of ["图片", "视频", "语音", "资产库"])
    expect(screen.getByRole("button", { name })).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("画面描述"), "图片草稿");
  await userEvent.click(screen.getByRole("button", { name: "语音" }));
  await userEvent.type(await screen.findByLabelText("台词"), "你好，今天过得怎么样？");
  await userEvent.type(screen.getByLabelText("声音描述"), "成年女声，温柔");
  await userEvent.click(screen.getByRole("button", { name: "生成语音" }));
  expect(await screen.findByLabelText("生成音频")).toHaveAttribute(
    "src",
    "/api/files/audio-result",
  );
  expect(screen.getByRole("link", { name: "下载音频 ↓" })).toHaveAttribute(
    "href",
    "/api/files/audio-result?download=true",
  );
  expect(screen.queryByRole("button", { name: "用于图片编辑 →" })).not.toBeInTheDocument();
  const calls = api.mock.calls.filter(
    ([url, opts]) => url === "/api/jobs" && opts?.method === "POST",
  );
  expect(calls).toHaveLength(1);
  expect(JSON.parse(String(calls[0][1]?.body))).toMatchObject({ audio_format: "mp3" });
  expect(new Headers(calls[0][1]?.headers).get("X-CSRF-Token")).toBe("csrf");
  await userEvent.click(screen.getByRole("button", { name: "图片" }));
  expect(screen.getByLabelText("画面描述")).toHaveValue("图片草稿");
  await userEvent.click(screen.getByRole("button", { name: "语音" }));
  await waitFor(() => expect(screen.getByLabelText("台词")).toHaveValue("你好，今天过得怎么样？"));
});

it("历史根据明确的源/参考ID显示身份，不依赖inputs数组顺序", async () => {
  const file = (id: string) => ({
    id,
    name: `${id}.wav`,
    width: 0,
    height: 0,
    deleted: false,
    media_type: "audio/wav",
  });
  const job = {
    id: "converted",
    workflow: "voice_convert",
    target_id: "biden-source",
    reference_id: "trump-reference",
    status: "completed",
    prompt: "",
    seed: 42,
    created_at: "2026-11-08T00:00:00Z",
    error: null,
    inputs: [file("trump-reference"), file("biden-source")],
    outputs: [],
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path === "/api/jobs/active") return Response.json({ jobs: [] });
    if (path.startsWith("/api/jobs"))
      return Response.json({ jobs: [job], total: 1, page: 1, page_size: 12, snapshot: 1 });
    throw new Error(path);
  });
  render(<App />);
  expect(await screen.findByLabelText("原录音对照")).toHaveAttribute(
    "src",
    "/api/files/biden-source",
  );
  expect(screen.getByLabelText("目标参考音对照")).toHaveAttribute(
    "src",
    "/api/files/trump-reference",
  );
});

it("语音区能发现通话入口，切换到通话无需选择人物图片", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path === "/api/audio/models") return Response.json({ models: [] });
    if (path === "/api/jobs/active") return Response.json({ jobs: [] });
    if (path.startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 1 });
    throw new Error(path);
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "语音" }));
  await userEvent.click(screen.getByRole("button", { name: "语音通话" }));
  expect(screen.getByRole("button", { name: "开始语音通话" })).toBeInTheDocument();
  expect(screen.getByLabelText("通话人物设定")).toBeInTheDocument();
  expect(screen.queryByLabelText("对话人物图片")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "语音制作" }));
  expect(screen.queryByRole("button", { name: "开始语音通话" })).not.toBeInTheDocument();
});

it("语音保存默认MP3，可切换WAV并在重新打开后保留", async () => {
  localStorage.setItem("studio-domain", "audio");
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path === "/api/audio/models")
      return Response.json({
        models: [
          {
            id: "ming3",
            label: "Ming",
            workflow: "tts",
            available: true,
            capabilities: { voice_design: true },
          },
        ],
      });
    if (path === "/api/jobs" && options?.method === "POST")
      return Response.json({
        ...JSON.parse(String(options.body)),
        status: "completed",
        inputs: [],
        outputs: [],
        created_at: "2026-12-14T00:00:00Z",
      });
    if (path === "/api/jobs/active") return Response.json({ jobs: [] });
    if (path.startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 1 });
    throw new Error(path);
  });
  const { unmount } = render(<App />);
  expect(await screen.findByLabelText("语音保存格式")).toHaveValue("mp3");
  await userEvent.selectOptions(screen.getByLabelText("语音保存格式"), "wav");
  await userEvent.type(await screen.findByLabelText("台词"), "你好");
  await userEvent.type(screen.getByLabelText("声音描述"), "温柔女声");
  await userEvent.click(screen.getByRole("button", { name: "生成语音" }));
  await waitFor(() =>
    expect(
      api.mock.calls.some(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
    ).toBe(true),
  );
  const submission = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(submission?.[1]?.body))).toMatchObject({ audio_format: "wav" });
  unmount();
  render(<App />);
  expect(await screen.findByLabelText("语音保存格式")).toHaveValue("wav");
  await userEvent.click(screen.getByRole("button", { name: "音频工具" }));
  expect(screen.getByRole("button", { name: "WAV 转 MP3" })).toBeInTheDocument();
});
