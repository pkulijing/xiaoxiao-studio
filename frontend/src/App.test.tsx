import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import { TestUploadXHR } from "./testUploadXHR";

it("音乐入口提交后展示音频和参数，并可回填音乐表单", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let created: Job | null = null;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/music/capabilities")
      return Response.json({
        available: true,
        models: [{ id: "heartmula3", label: "HeartMuLa", available: true, tier: "default" }],
      });
    if (url === "/api/jobs" && options?.method === "POST") {
      created = {
        ...JSON.parse(String(options.body)),
        status: "completed",
        inputs: [],
        outputs: [
          {
            id: "music-output",
            name: "song.wav",
            media_type: "audio/wav",
            duration: 28.75,
            deleted: false,
            width: 0,
            height: 0,
          },
        ],
        music_model: "HeartMuLa 3B · happy-new-year",
        music_precision: "BF16 / codec FP32",
        created_at: "2026-11-17",
        error: null,
      } as Job;
      return Response.json(created);
    }
    if (created && (url === "/api/jobs" || String(url).startsWith("/api/jobs?")))
      return historyResponse({ jobs: [created] });
    return fallback?.(url, options) as Promise<Response>;
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "音乐" }));
  const submit = await screen.findByRole("button", { name: "生成音乐" });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.change(screen.getByLabelText("音乐风格"), { target: { value: "piano pop" } });
  await userEvent.click(submit);
  expect(await screen.findByRole("link", { name: "下载音频 ↓" })).toHaveAttribute(
    "href",
    "/api/files/music-output?download=true",
  );
  expect(screen.getByText("实际时长 28.8 秒")).toBeInTheDocument();
  const sent = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(sent?.[1]?.body))).toMatchObject({
    workflow: "music",
    music_engine: "heartmula3",
    music_seconds: 60,
  });
  fireEvent.change(screen.getByLabelText("音乐风格"), { target: { value: "changed" } });
  await userEvent.click(screen.getByRole("button", { name: "复用音乐参数" }));
  expect(screen.getByLabelText("音乐风格")).toHaveValue("piano pop");
  fireEvent.change(screen.getByLabelText("音乐风格"), { target: { value: "edited piano" } });
  await userEvent.click(screen.getByRole("button", { name: "视频" }));
  await userEvent.click(screen.getByRole("button", { name: "音乐" }));
  expect(screen.getByLabelText("音乐风格")).toHaveValue("edited piano");
});

it("H3文生图可从图片页提交且不携带旧的参考图", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/jobs" && options?.method === "POST") {
      return Response.json({
        ...JSON.parse(String(options.body)),
        status: "queued",
        inputs: [],
        outputs: [],
        created_at: "2026-11-16",
        error: null,
      });
    }
    return fallback?.(url, options) as Promise<Response>;
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片生图" }));
  await userEvent.selectOptions(screen.getByLabelText("生图模型"), "h3_image");
  await userEvent.type(screen.getByLabelText("画面描述"), "蓝色毛衣的人像");
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await waitFor(() => {
    const call = api.mock.calls.find(
      ([url, options]) => url === "/api/jobs" && options?.method === "POST",
    );
    expect(JSON.parse(String(call?.[1]?.body))).not.toHaveProperty("enhance");
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
      workflow: "h3_image",
      target_id: null,
      reference_id: null,
    });
  });
});

it("H3编辑保留草稿模型、提交可选参考且不套用千问快速档", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/jobs" && options?.method === "POST") {
      return Response.json({
        ...JSON.parse(String(options.body)),
        status: "queued",
        inputs: [],
        outputs: [],
        created_at: "2026-11-16",
        error: null,
      });
    }
    return fallback?.(url, options) as Promise<Response>;
  });
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({
      workflow: "i2i",
      edit_model: "h3_image",
      prompt: "换成蓝毛衣",
      aspect: "portrait",
      seed: "42",
      fast: true,
      seconds: 5,
    }),
  );
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "a", name: "a.png", width: 768, height: 1024, deleted: false },
      reference: { id: "b", name: "b.png", width: 768, height: 1024, deleted: false },
    }),
  );
  render(<App />);
  expect(await screen.findByLabelText("编辑模型")).toHaveValue("h3_image");
  expect(screen.getByText("参考图片（可选）")).toBeInTheDocument();
  expect(screen.queryByLabelText(/快速模式/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "开始编辑" }));
  await waitFor(() => {
    const call = api.mock.calls.find(
      ([url, options]) => url === "/api/jobs" && options?.method === "POST",
    );
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
      workflow: "i2i",
      edit_model: "h3_image",
      target_id: "a",
      reference_id: "b",
      fast: false,
    });
  });
});

import type { Job } from "./api";

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
function historyResponse(body: { jobs: unknown[] }) {
  return Response.json({
    ...body,
    total: body.jobs.length,
    page: 1,
    page_size: 12,
    snapshot: body.jobs.length,
  });
}
function mockApi(authenticated = true) {
  const jobs: Job[] = [];
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    const path = String(url);
    if (path === "/api/session" || path === "/api/login")
      return Response.json({
        authenticated: path === "/api/login" || authenticated,
        csrf_token: "csrf",
      });
    if (path === "/api/health") return Response.json({ comfy_available: true, message: "已连接" });
    if (path === "/api/jobs" && options?.method === "POST") {
      const job: Job = {
        ...JSON.parse(String(options.body)),
        status: "queued",
        inputs: [],
        outputs: [],
        created_at: "2026-11-03T10:00:00Z",
        error: null,
      };
      jobs.unshift(job);
      return Response.json(job);
    }
    if (path === "/api/jobs/active")
      return Response.json({
        jobs: jobs.filter((job) =>
          ["submitting", "queued", "running", "unknown"].includes(job.status),
        ),
      });
    if (path === "/api/jobs" || path.startsWith("/api/jobs?")) return historyResponse({ jobs });
    if (path.startsWith("/api/jobs/")) {
      const job = jobs.find((item) => path === `/api/jobs/${item.id}`);
      return job ? Response.json(job) : Response.json({ detail: "任务不存在" }, { status: 404 });
    }
    if (path.startsWith("/api/assets?"))
      return Response.json({ assets: [], total: 0, page: 1, page_size: 24 });
    if (path === "/api/files") return Response.json({ files: [] });
    return Response.json({ detail: "unexpected" }, { status: 400 });
  });
}

it("opens continuous speech from the video page and submits its own endpoint", async () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let payload: Record<string, unknown> | null = null;
  let created: Job | null = null;
  localStorage.setItem("studio-domain", "video");
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "face", name: "portrait.png", width: 512, height: 512, deleted: false },
      reference: null,
    }),
  );
  api.mockImplementation(async (url, options) => {
    if (url === "/api/live-avatars/capabilities")
      return Response.json({ available: true, llm_available: false });
    if (url === "/api/live-avatars" && options?.method === "POST") {
      payload = JSON.parse(String(options.body));
      created = {
        ...payload,
        id: String(payload?.id),
        workflow: "live_avatar",
        prompt: String(payload?.prompt),
        seed: 42,
        status: "running",
        created_at: "2026-11-15",
        error: null,
        inputs: [],
        outputs: [],
        live_chunks: [],
      };
      return Response.json(created);
    }
    if (created && (url === "/api/jobs" || String(url).startsWith("/api/jobs?")))
      return historyResponse({ jobs: [created] });
    if (created && url === "/api/jobs/active") return Response.json({ jobs: [created] });
    return fallback?.(url, options) as Promise<Response>;
  });
  const view = render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "持续口播" }));
  fireEvent.change(screen.getByLabelText("口播正文"), {
    target: { value: "这里是一段持续口播正文，声音和画面应该逐步生成。" },
  });
  await waitFor(() => expect(screen.getByRole("button", { name: "开始持续口播" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "开始持续口播" }));
  await waitFor(() =>
    expect(payload).toMatchObject({
      workflow: "live_avatar",
      live_source: "text",
      target_id: "face",
    }),
  );
  expect(await screen.findByRole("region", { name: "持续口播播放" })).toBeInTheDocument();
  view.unmount();
});

it("长视频优先展示完整合并成片并标注总时长", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  const file = {
    id: "segment",
    name: "segment.mp4",
    width: 512,
    height: 512,
    deleted: false,
    media_type: "video/mp4" as const,
    duration: 10,
  };
  api.mockImplementation(async (url, options) => {
    if (String(url).split("?")[0] === "/api/jobs" && !options?.method)
      return historyResponse({
        jobs: [
          {
            id: "long",
            workflow: "long_video",
            status: "completed",
            prompt: "长视频测试",
            seed: 42,
            created_at: "2026-11-15T00:00:00Z",
            error: null,
            inputs: [],
            outputs: [file, { ...file, id: "final", duration: 120 }],
            final_id: "final",
            seconds: 120,
            segments: [],
          },
        ],
      });
    return fallback?.(url, options) ?? Response.json({});
  });
  const { container } = render(<App />);
  await screen.findByText("合并成片 · 120 秒");
  expect(container.querySelectorAll("video")[0]).toHaveAttribute("src", "/api/files/final");
});
it("恢复会话并提交 MOSS，使用 CSRF 且只提交一次", async () => {
  const fetch = mockApi();
  render(<App />);
  await screen.findByRole("button", { name: "开始生成" });
  await userEvent.type(screen.getByLabelText("画面描述"), "雨后山间的小木屋");
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await screen.findByText("排队中");
  const calls = fetch.mock.calls.filter(
    ([url, opts]) => url === "/api/jobs" && opts?.method === "POST",
  );
  expect(calls).toHaveLength(1);
  expect(new Headers(calls[0][1]?.headers).get("X-CSRF-Token")).toBe("csrf");
});
it("修改口令校验长度和两次一致，成功更新CSRF会话并清空输入", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/password")
      return Response.json({ authenticated: true, csrf_token: "new-csrf" });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await screen.findByRole("button", { name: "开始生成" });
  await userEvent.click(screen.getByText("修改访问口令"));
  const password = screen.getByLabelText("新访问口令");
  const confirm = screen.getByLabelText("再次输入新口令");
  const save = screen.getByRole("button", { name: "保存新口令" });
  await userEvent.type(password, "短口令");
  await userEvent.type(confirm, "短口令");
  expect(save).toBeDisabled();
  await userEvent.clear(password);
  await userEvent.type(password, "好记的中文口令");
  expect(save).toBeDisabled();
  await userEvent.clear(confirm);
  await userEvent.type(confirm, "好记的中文口令");
  expect(save).toBeEnabled();
  await userEvent.click(save);
  await screen.findByText("已更新，此设备记住30天");
  expect(password).toHaveValue("");
  expect(confirm).toHaveValue("");
  const changed = api.mock.calls.find(([url]) => url === "/api/password");
  expect(JSON.parse(String(changed?.[1]?.body))).toEqual({ password: "好记的中文口令" });
  expect(new Headers(changed?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf");
  await userEvent.type(screen.getByLabelText("画面描述"), "风景");
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await screen.findByText("排队中");
  const submitted = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(new Headers(submitted?.[1]?.headers).get("X-CSRF-Token")).toBe("new-csrf");
});
it("口令超过128字符不能保存，保存失败保留输入和未知提交", async () => {
  const payload = {
    id: "unknown",
    workflow: "moss",
    prompt: "原画",
    aspect: "portrait",
    seed: null,
    target_id: null,
    reference_id: null,
    fast: true,
  };
  localStorage.setItem("studio-pending", JSON.stringify({ id: payload.id, payload }));
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/password")
      return Response.json({ detail: "保存失败，请重试" }, { status: 503 });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await screen.findByRole("button", { name: "开始生成" });
  await userEvent.click(screen.getByText("修改访问口令"));
  const password = screen.getByLabelText("新访问口令");
  const confirm = screen.getByLabelText("再次输入新口令");
  const save = screen.getByRole("button", { name: "保存新口令" });
  fireEvent.change(password, { target: { value: "口".repeat(129) } });
  fireEvent.change(confirm, { target: { value: "口".repeat(129) } });
  expect(save).toBeDisabled();
  fireEvent.change(password, { target: { value: "好记的中文口令" } });
  fireEvent.change(confirm, { target: { value: "好记的中文口令" } });
  await userEvent.click(save);
  await screen.findByText("保存失败，请重试");
  expect(password).toHaveValue("好记的中文口令");
  expect(JSON.parse(localStorage.getItem("studio-pending") || "null")).toEqual({
    id: payload.id,
    payload,
  });
});
it("响应丢失后刷新保留原任务参数和 ID，编辑表单不能生成第二份", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let fail = true;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/jobs" && options?.method === "POST") {
      if (fail) throw new TypeError("响应丢失");
    }
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  const first = render(<App />);
  await userEvent.type(await screen.findByLabelText("画面描述"), "原始画面");
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await screen.findByText("响应丢失");
  const original = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  first.unmount();
  render(<App />);
  await userEvent.type(await screen.findByLabelText("画面描述"), "另一幅画");
  expect(screen.getByRole("button", { name: "开始生成" })).toBeDisabled();
  fail = false;
  await userEvent.click(screen.getByRole("button", { name: "重试原任务" }));
  await screen.findByText("排队中");
  const submits = api.mock.calls.filter(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(submits).toHaveLength(2);
  expect(submits[1][1]?.body).toBe(original?.[1]?.body);
  expect(localStorage.getItem("studio-pending")).toBeNull();
});
it("另一页面删除底图后首次提交404不锁死，重新上传可正常创建新任务", async () => {
  const target = { id: "target-old", name: "target.png", width: 100, height: 100, deleted: false };
  const reference = { ...target, id: "reference" };
  localStorage.setItem("studio-selection", JSON.stringify({ target, reference }));
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let deleted = false;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files/target-old/delete") {
      deleted = true;
      return Response.json({ deleted: true });
    }
    if (url === "/api/files" && options?.method === "POST")
      return Response.json({ ...target, id: "target-new" });
    if (
      url === "/api/jobs" &&
      options?.method === "POST" &&
      deleted &&
      JSON.parse(String(options.body)).target_id === "target-old"
    )
      return Response.json({ detail: "图片不存在" }, { status: 404 });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await screen.findByRole("img", { name: "底图" });
  // 模拟另一手机页面已成功删除这张未引用上传，当前页面仍保留旧选择。
  await fetch("/api/files/target-old/delete", { method: "POST" });
  await userEvent.click(screen.getByRole("button", { name: "开始换头" }));
  await screen.findByText("图片不存在");
  expect(localStorage.getItem("studio-pending")).toBeNull();
  expect(screen.queryByRole("button", { name: "重试原任务" })).not.toBeInTheDocument();
  await userEvent.upload(
    screen.getByLabelText(/底图/, { selector: "input" }),
    new File(["png"], "new.png", { type: "image/png" }),
  );
  await waitFor(() => expect(screen.getByRole("button", { name: "开始换头" })).toBeEnabled());
  await userEvent.click(screen.getByRole("button", { name: "开始换头" }));
  await screen.findByText("排队中");
  const submits = api.mock.calls.filter(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(submits).toHaveLength(2);
  expect(JSON.parse(String(submits[0][1]?.body)).id).not.toBe(
    JSON.parse(String(submits[1][1]?.body)).id,
  );
});
it.each([400, 404, 409, 422])("未知提交重试遇到%s，只有按 ID 查询明确404才释放", async (status) => {
  const payload = {
    id: "unknown",
    workflow: "moss",
    prompt: "原画",
    aspect: "portrait",
    seed: null,
    target_id: null,
    reference_id: null,
    fast: true,
  };
  localStorage.setItem("studio-pending", JSON.stringify({ id: payload.id, payload }));
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/jobs" && options?.method === "POST")
      return Response.json({ detail: "任务未登记" }, { status });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "重试原任务" }));
  await screen.findByText("任务未登记");
  expect(
    api.mock.calls.filter(([url, options]) => url === "/api/jobs/unknown" && !options?.method)
      .length,
  ).toBeGreaterThanOrEqual(2);
  expect(localStorage.getItem("studio-pending")).toBeNull();
});
it.each(["exists", "network", "unauthorized", "server"])(
  "未知提交4xx之后核对为%s，保留或恢复原任务",
  async (scenario) => {
    const payload = {
      id: "unknown",
      workflow: "moss",
      prompt: "原画",
      aspect: "portrait",
      seed: null,
      target_id: null,
      reference_id: null,
      fast: true,
    };
    localStorage.setItem("studio-pending", JSON.stringify({ id: payload.id, payload }));
    const api = mockApi();
    const fallback = api.getMockImplementation();
    let retried = false;
    let confirmedJob: Record<string, unknown> | null = null;
    api.mockImplementation(async (url, options) => {
      if (url === "/api/jobs" && options?.method === "POST") {
        retried = true;
        return Response.json({ detail: "图片不存在" }, { status: 404 });
      }
      if (url === "/api/jobs/unknown" && retried) {
        if (scenario === "network") throw new TypeError("网络中断");
        if (scenario === "unauthorized")
          return Response.json({ detail: "请重新登录" }, { status: 401 });
        if (scenario === "server") return Response.json({ detail: "内部错误" }, { status: 500 });
        confirmedJob = {
          ...payload,
          status: "queued",
          inputs: [],
          outputs: [],
          created_at: "2026-11-03T10:00:00Z",
          error: null,
        };
        return Response.json(confirmedJob);
      }
      if (
        (url === "/api/jobs" || String(url).startsWith("/api/jobs?")) &&
        !options?.method &&
        confirmedJob
      )
        return historyResponse({ jobs: [confirmedJob] });
      if (fallback) return fallback(url, options);
      throw new Error("缺少 mock");
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "重试原任务" }));
    if (scenario === "exists") {
      await screen.findByText("排队中");
      expect(localStorage.getItem("studio-pending")).toBeNull();
    } else {
      if (scenario === "unauthorized") await screen.findByLabelText("访问口令");
      else await screen.findByText(scenario === "network" ? "网络中断" : "内部错误");
      expect(JSON.parse(localStorage.getItem("studio-pending") || "null")).toEqual({
        id: payload.id,
        payload,
      });
    }
    expect(
      api.mock.calls.filter(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
    ).toHaveLength(1);
  },
);
it("上传选图刷新后恢复，移除只清空选择，历史上传在资产库按需查看", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  const file = { id: "orphan", name: "phone.jpg", width: 100, height: 100, deleted: false };
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files")
      return Response.json(options?.method === "POST" ? file : { files: [file] });
    if (String(url).startsWith("/api/assets?"))
      return Response.json({
        assets: [
          {
            ...file,
            source: "input",
            available: true,
            job_ids: [],
            can_delete: true,
            delete_reason: null,
          },
        ],
        total: 1,
        page: 1,
        page_size: 24,
      });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  const first = render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  await userEvent.upload(
    screen.getByLabelText(/底图/, { selector: "input" }),
    new File(["jpg"], "phone.jpg", { type: "image/jpeg" }),
  );
  await screen.findByRole("img", { name: "底图" });
  first.unmount();
  render(<App />);
  expect(await screen.findByRole("img", { name: "底图" })).toHaveAttribute(
    "src",
    "/api/files/orphan",
  );
  await userEvent.click(screen.getByRole("button", { name: "移除选择" }));
  await waitFor(() => expect(screen.queryByRole("img", { name: "底图" })).not.toBeInTheDocument());
  expect(api.mock.calls.some(([url]) => String(url).endsWith("/delete"))).toBe(false);
  expect(api.mock.calls.some(([url]) => String(url).startsWith("/api/assets?"))).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "资产库" }));
  expect(await screen.findByText("phone.jpg")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "清理 phone.jpg" })).toBeEnabled();
});
it("Seed 限定为 0 到 4294967295", async () => {
  mockApi();
  render(<App />);
  await userEvent.type(await screen.findByLabelText("画面描述"), "风景");
  await userEvent.click(screen.getByText("高级设置"));
  await userEvent.type(screen.getByLabelText("Seed（留空则随机）"), "4294967296");
  expect(screen.getByRole("button", { name: "开始生成" })).toBeDisabled();
});
it("会话过期的 401 会显示登录入口", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (String(url).split("?")[0] === "/api/jobs")
      return Response.json({ detail: "请重新登录" }, { status: 401 });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  expect(await screen.findByLabelText("访问口令")).toBeInTheDocument();
});
it("重试未知任务遇到过期会话不能丢失原提交", async () => {
  const pending = {
    id: "original",
    payload: {
      id: "original",
      workflow: "moss",
      prompt: "原画",
      aspect: "portrait",
      seed: null,
      target_id: null,
      reference_id: null,
      fast: true,
    },
  };
  localStorage.setItem("studio-pending", JSON.stringify(pending));
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/jobs" && options?.method === "POST")
      return Response.json({ detail: "请重新登录" }, { status: 401 });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "重试原任务" }));
  await screen.findByLabelText("访问口令");
  expect(JSON.parse(localStorage.getItem("studio-pending") || "null")).toEqual(pending);
});
it("按 ID 确认原任务后解除待核对状态且不重复提交", async () => {
  const payload = {
    id: "original",
    workflow: "moss",
    prompt: "原画",
    aspect: "portrait",
    seed: null,
    target_id: null,
    reference_id: null,
    fast: true,
  };
  localStorage.setItem("studio-pending", JSON.stringify({ id: payload.id, payload }));
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/jobs/original")
      return Response.json({
        ...payload,
        status: "queued",
        inputs: [],
        outputs: [],
        created_at: "2026-11-03T10:00:00Z",
        error: null,
      });
    if (String(url).split("?")[0] === "/api/jobs")
      return historyResponse({
        jobs: [
          {
            ...payload,
            status: "queued",
            inputs: [],
            outputs: [],
            created_at: "2026-11-03T10:00:00Z",
            error: null,
          },
        ],
      });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await screen.findByText("排队中");
  expect(screen.queryByRole("button", { name: "重试原任务" })).not.toBeInTheDocument();
  expect(localStorage.getItem("studio-pending")).toBeNull();
  expect(api.mock.calls.some(([url]) => url === "/api/jobs/original")).toBe(true);
  expect(
    api.mock.calls.some(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
  ).toBe(false);
});
it("登录成功后显示工作流，缺少双图不能提交换头", async () => {
  mockApi(false);
  render(<App />);
  await userEvent.type(await screen.findByLabelText("访问口令"), "password");
  await userEvent.click(screen.getByRole("button", { name: "进入画室" }));
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "开始换头" })).toBeDisabled());
  expect(screen.getByText(/HEIC/)).toBeInTheDocument();
});
it("刷新恢复作品，提供下载，删除前确认且显示逐项失败", async () => {
  const file = { id: "output", name: "result.png", width: 1024, height: 1024, deleted: false };
  const job: Job = {
    id: "job",
    workflow: "moss",
    status: "completed",
    prompt: "一幅画",
    seed: 42,
    created_at: "2026-11-03T10:00:00Z",
    error: null,
    inputs: [],
    outputs: [file],
  };
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (String(url).split("?")[0] === "/api/jobs") return historyResponse({ jobs: [job] });
    if (url === "/api/jobs/job/files")
      return Response.json({
        deleted: false,
        results: [{ id: "output", deleted: false, error: "图片被其他任务引用" }],
      });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  expect(await screen.findByRole("link", { name: "下载图片 ↓" })).toHaveAttribute(
    "href",
    "/api/files/output?download=true",
  );
  await userEvent.click(screen.getByRole("button", { name: "删除电脑副本" }));
  expect(api.mock.calls.some(([url]) => url === "/api/jobs/job/files")).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByText(/部分副本未删除：图片被其他任务引用/)).toBeInTheDocument();
});
it.each(["", "雨后山间的小木屋"])(
  "换头不携带 MOSS 描述（%s），使用独立 ID 并清空表单",
  async (prompt) => {
    const api = mockApi();
    const fallback = api.getMockImplementation();
    let count = 0;
    api.mockImplementation(async (url, options) => {
      if (url === "/api/files" && options?.method === "POST")
        return Response.json({
          id: `input-${++count}`,
          name: "phone.jpg",
          width: 100,
          height: 100,
          deleted: false,
        });
      if (fallback) return fallback(url, options);
      throw new Error("缺少 mock");
    });
    render(<App />);
    await screen.findByRole("button", { name: "开始生成" });
    if (prompt) await userEvent.type(screen.getByLabelText("画面描述"), prompt);
    await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
    await userEvent.click(screen.getByRole("button", { name: "换头" }));
    await userEvent.click(screen.getByRole("button", { name: "图片生图" }));
    expect(screen.getByLabelText("画面描述")).toHaveValue(prompt);
    await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
    await userEvent.click(await screen.findByRole("button", { name: "换头" }));
    await userEvent.upload(
      screen.getByLabelText(/底图/, { selector: "input" }),
      new File(["jpg"], "phone.jpg", { type: "image/jpeg" }),
    );
    await userEvent.upload(
      screen.getByLabelText(/身份参考/, { selector: "input" }),
      new File(["jpg"], "face.jpg", { type: "image/jpeg" }),
    );
    await waitFor(() => expect(screen.getByRole("button", { name: "开始换头" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "开始换头" }));
    await screen.findByText("排队中");
    const submit = api.mock.calls.find(
      ([url, options]) => url === "/api/jobs" && options?.method === "POST",
    );
    expect(JSON.parse(String(submit?.[1]?.body))).toMatchObject({
      workflow: "qwen",
      prompt: "",
      target_id: "input-1",
      reference_id: "input-2",
      fast: true,
    });
    expect(screen.getByRole("button", { name: "开始换头" })).toBeDisabled();
  },
);
it.each(["image/jpeg", "image/png", "image/webp"])(
  "相册返回无后缀文件名时按 MIME 上传 %s",
  async (type) => {
    const api = mockApi();
    const fallback = api.getMockImplementation();
    api.mockImplementation(async (url, options) => {
      if (url === "/api/files" && options?.method === "POST")
        return Response.json({ id: "photo", name: "photo.png", width: 768, height: 1024 });
      if (fallback) return fallback(url, options);
      throw new Error("缺少 mock");
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
    await userEvent.click(await screen.findByRole("button", { name: "换头" }));
    await userEvent.upload(
      screen.getByLabelText(/底图/, { selector: "input" }),
      new File(["photo"], "1000070541", { type }),
    );
    await waitFor(() =>
      expect(screen.getByAltText("底图")).toHaveAttribute("src", "/api/files/photo"),
    );
    expect(
      api.mock.calls.some(([url, opts]) => url === "/api/files" && opts?.method === "POST"),
    ).toBe(true);
  },
);
it("长文件名使用短名提交，不读取安卓相册 File.size", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files" && options?.method === "POST")
      return Response.json({ id: "long-name", name: "photo.png", width: 768, height: 1024 });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  const file = new File(["photo"], `${"照片".repeat(5000)}.jpg`, { type: "image/jpeg" });
  const size = vi.spyOn(file, "size", "get").mockImplementation(() => {
    throw new Error("不应读取相册临时文件的 size");
  });
  await userEvent.upload(screen.getByLabelText(/底图/, { selector: "input" }), file);
  await screen.findByAltText("底图");
  expect(size).not.toHaveBeenCalled();
  const post = api.mock.calls.find(
    ([url, opts]) => url === "/api/files" && opts?.method === "POST",
  );
  expect(post).toBeDefined();
  expect(((post?.[1]?.body as FormData).get("file") as File).name).toBe("upload.jpg");
});
it("替换图片时在选图处显示上传状态，失败后保留旧图并展示原因", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let finish: ((response: Response) => void) | undefined;
  let count = 0;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files" && options?.method === "POST") {
      if (++count === 1)
        return Response.json({ id: "old", name: "old.png", width: 32, height: 24 });
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    }
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  const input = screen.getByLabelText(/底图/, { selector: "input" });
  await userEvent.upload(input, new File(["a"], "a.jpg", { type: "image/jpeg" }));
  await screen.findByAltText("底图");
  await userEvent.upload(input, new File(["b"], "b.jpg", { type: "image/jpeg" }));
  expect(screen.getByRole("status", { name: "底图上传状态" })).toHaveTextContent("正在上传");
  await act(async () => finish?.(Response.json({ detail: "图片无法解码" }, { status: 400 })));
  expect(screen.getByRole("status", { name: "底图上传状态" })).toHaveTextContent("图片无法解码");
  expect(screen.getByAltText("底图")).toHaveAttribute("src", "/api/files/old");
  expect(input).toBeEnabled();
});
it("慢上传不设置60秒取消，展示真实进度和服务器处理，支持取消后重选", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  const timer = vi.spyOn(window, "setTimeout");
  let finish: ((response: Response) => void) | undefined;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files" && options?.method === "POST")
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  const input = screen.getByLabelText(/底图/, { selector: "input" });
  await userEvent.upload(input, new File(["a"], "a.jpg", { type: "image/jpeg" }));
  expect(timer.mock.calls.some(([, delay]) => delay === 60_000)).toBe(false);
  const old = TestUploadXHR.latest;
  act(() =>
    old.upload.onprogress?.({ lengthComputable: true, loaded: 37, total: 100 } as ProgressEvent),
  );
  expect(screen.getByRole("status", { name: "底图上传状态" })).toHaveTextContent("37%");
  expect(screen.getByRole("progressbar", { name: "底图上传进度" })).toHaveAttribute("value", "37");
  act(() => old.upload.onload?.());
  expect(screen.getByRole("status", { name: "底图上传状态" })).toHaveTextContent("服务器处理中");
  expect(screen.queryByAltText("底图")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "取消上传" }));
  expect(input).toBeEnabled();
  expect(screen.getByRole("status", { name: "底图上传状态" })).toHaveTextContent("已取消");
  await act(async () => finish?.(Response.json({ id: "stale" })));
  expect(screen.queryByAltText("底图")).not.toBeInTheDocument();
  await userEvent.upload(input, new File(["b"], "b.jpg", { type: "image/jpeg" }));
  expect(screen.getByRole("button", { name: "取消上传" })).toBeInTheDocument();
  await act(async () => finish?.(Response.json({ id: "new", name: "new.png" })));
  expect(screen.getByAltText("底图")).toHaveAttribute("src", "/api/files/new");
});
it("HEIC 明确报错且不向电脑上传", async () => {
  const api = mockApi();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  const user = userEvent.setup({ applyAccept: false });
  await user.upload(
    screen.getByLabelText(/底图/, { selector: "input" }),
    new File(["heic"], "phone.HEIC", { type: "image/heic" }),
  );
  expect(await screen.findByRole("alert")).toHaveTextContent("HEIC 请先转换格式");
  expect(
    api.mock.calls.some(([url, options]) => url === "/api/files" && options?.method === "POST"),
  ).toBe(false);
});
it("提交中连续点击只发一次请求，卸载清理轮询和正在进行的查询", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let resolve: ((response: Response) => void) | undefined;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/jobs" && options?.method === "POST")
      return new Promise<Response>((done) => {
        resolve = done;
      });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  const clear = vi.spyOn(window, "clearInterval");
  const view = render(<App />);
  await userEvent.type(await screen.findByLabelText("画面描述"), "山间");
  const button = screen.getByRole("button", { name: "开始生成" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(
    api.mock.calls.filter(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
  ).toHaveLength(1);
  await act(async () =>
    resolve?.(
      Response.json({
        id: "one",
        workflow: "moss",
        status: "queued",
        prompt: "山间",
        seed: 1,
        created_at: "2026-11-03T10:00:00Z",
        error: null,
        inputs: [],
        outputs: [],
      }),
    ),
  );
  const query = api.mock.calls.find(
    ([url, options]) => String(url).split("?")[0] === "/api/jobs" && !options?.method,
  );
  view.unmount();
  expect(clear).toHaveBeenCalled();
  expect(query?.[1]?.signal?.aborted).toBe(true);
});

it.each(["i2i", "i2v"])("%s 单图入口需要图片和指令，视频默认5秒且只传单图", async (workflow) => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files" && options?.method === "POST")
      return Response.json({
        id: "single",
        name: "input.png",
        width: 100,
        height: 100,
        deleted: false,
      });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  if (workflow === "i2v")
    await userEvent.click(await screen.findByRole("button", { name: "视频" }));
  await userEvent.click(
    await screen.findByRole("button", { name: workflow === "i2i" ? "图片编辑" : "图生视频" }),
  );
  const submitName = workflow === "i2i" ? "开始编辑" : "生成视频";
  expect(screen.getByRole("button", { name: submitName })).toBeDisabled();
  await userEvent.upload(
    screen.getByLabelText(/输入图片/, { selector: "input" }),
    new File(["png"], "input.png", { type: "image/png" }),
  );
  expect(screen.getByRole("button", { name: submitName })).toBeDisabled();
  await userEvent.type(
    screen.getByLabelText(workflow === "i2i" ? "编辑指令" : "动作、镜头与声音描述"),
    "让树叶随风摆动",
  );
  if (workflow === "i2v") expect(screen.getByLabelText("视频长度")).toHaveValue("5");
  else {
    await userEvent.click(screen.getByText("高级设置"));
    await userEvent.click(screen.getByLabelText(/快速模式/));
  }
  await userEvent.click(screen.getByRole("button", { name: submitName }));
  await screen.findByText("排队中");
  const submit = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  const payload = JSON.parse(String(submit?.[1]?.body));
  expect(payload).toMatchObject({
    workflow,
    target_id: "single",
    reference_id: null,
    prompt: "让树叶随风摆动",
  });
  if (workflow === "i2v") expect(payload.seconds).toBe(5);
  else expect(payload.fast).toBe(false);
});

it("图片编辑可选择 MOSS 质量档，隐藏千问加速并提交引擎及单张参考图", async () => {
  const api = mockApi();
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "portrait", name: "portrait.png", width: 768, height: 1024, deleted: false },
      reference: null,
    }),
  );
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(screen.getByRole("button", { name: "自定义编辑" }));
  expect(screen.getByLabelText("编辑模型")).toHaveValue("qwen");
  await userEvent.click(screen.getByText("高级设置"));
  expect(screen.getByLabelText(/快速模式/)).toBeChecked();
  await userEvent.selectOptions(screen.getByLabelText("编辑模型"), "moss");
  expect(screen.queryByLabelText(/快速模式/)).not.toBeInTheDocument();
  expect(screen.getByText("MOSS 图片编辑 · 质量档")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("编辑指令"), "把上衣改成红色，保留人物肤质");
  await userEvent.click(screen.getByRole("button", { name: "开始编辑" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    workflow: "i2i",
    edit_model: "moss",
    target_id: "portrait",
    reference_id: null,
    prompt: "把上衣改成红色，保留人物肤质",
    fast: false,
  });
  expect(screen.getByText("图片编辑 · MOSS")).toBeInTheDocument();
});

it("MOSS 编辑模型随草稿恢复，切回千问保留原加速选项，其他工作流不携带编辑引擎", async () => {
  const api = mockApi();
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({
      workflow: "i2i",
      edit_model: "moss",
      prompt: "保留自然皮肤",
      fast: true,
    }),
  );
  const view = render(<App />);
  await screen.findByRole("button", { name: "开始编辑" });
  expect(screen.getByLabelText("编辑模型")).toHaveValue("moss");
  await userEvent.selectOptions(screen.getByLabelText("编辑模型"), "qwen");
  await userEvent.click(screen.getByText("高级设置"));
  expect(screen.getByLabelText(/快速模式/)).toBeChecked();
  await userEvent.selectOptions(screen.getByLabelText("编辑模型"), "moss");
  expect(JSON.parse(localStorage.getItem("studio-draft") ?? "{}").edit_model).toBe("moss");
  await userEvent.click(screen.getByRole("button", { name: "图片生图" }));
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).not.toHaveProperty("edit_model");
  view.unmount();
});

it("图片编辑历史显示 MOSS 引擎，旧历史缺少引擎时显示千问", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (String(url).split("?")[0] === "/api/jobs" && !options?.method)
      return historyResponse({
        jobs: [
          {
            id: "moss-edit",
            workflow: "i2i",
            edit_model: "moss",
            status: "completed",
            prompt: "红色外套",
            seed: 1,
            created_at: "2026-11-15",
            inputs: [],
            outputs: [],
            error: null,
          },
          {
            id: "old-edit",
            workflow: "i2i",
            status: "completed",
            prompt: "蓝色外套",
            seed: 1,
            created_at: "2026-11-15",
            inputs: [],
            outputs: [],
            error: null,
          },
        ],
      });
    return fallback?.(url, options) ?? Response.json({});
  });
  render(<App />);
  expect(await screen.findByText("图片编辑 · MOSS")).toBeInTheDocument();
  expect(screen.getByText("图片编辑 · 千问")).toBeInTheDocument();
});

it("MOSS 未确认提交恢复后保留原引擎，修改表单不会修改重试参数", async () => {
  const api = mockApi();
  const id = "86f29e28-86fd-46e1-bb3a-18b76fe90f88";
  localStorage.setItem(
    "studio-pending",
    JSON.stringify({
      id,
      payload: {
        id,
        workflow: "i2i",
        edit_model: "moss",
        prompt: "换成毛衣",
        target_id: "portrait",
        reference_id: null,
        seed: 42,
        aspect: "portrait",
        fast: false,
      },
    }),
  );
  render(<App />);
  expect(await screen.findByText(/原任务：图片编辑 · MOSS/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "图片编辑" }));
  await userEvent.selectOptions(screen.getByLabelText("编辑模型"), "qwen");
  await userEvent.type(screen.getByLabelText("编辑指令"), "另一条编辑指令");
  await userEvent.click(screen.getByRole("button", { name: "重试原任务" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    id,
    edit_model: "moss",
    fast: false,
  });
});

it.each([2, 3, 4, 5, 6, 7, 8])("视频可选择%d秒，非法值不能提交", async (seconds) => {
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "single", name: "input.png", width: 100, height: 100, deleted: false },
      reference: null,
    }),
  );
  const api = mockApi();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "视频" }));
  await userEvent.click(await screen.findByRole("button", { name: "图生视频" }));
  await userEvent.type(screen.getByLabelText("动作、镜头与声音描述"), "微风");
  const control = screen.getByLabelText("视频长度");
  expect(Array.from((control as HTMLSelectElement).options).map((option) => option.value)).toEqual([
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
  ]);
  fireEvent.change(control, { target: { value: "9" } });
  expect(screen.getByRole("button", { name: "生成视频" })).toBeDisabled();
  await userEvent.selectOptions(control, String(seconds));
  await userEvent.click(screen.getByRole("button", { name: "生成视频" }));
  await screen.findByText("排队中");
  const submit = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(submit?.[1]?.body)).seconds).toBe(seconds);
});

it("视频内联播放下载且不能复用，所有图片结果提供编辑和视频复用", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  const file = {
    id: "video",
    name: "clip.mp4",
    width: 640,
    height: 480,
    deleted: false,
    media_type: "video/mp4",
    duration: 8,
  };
  api.mockImplementation(async (url, options) => {
    if (String(url).split("?")[0] === "/api/jobs")
      return historyResponse({
        jobs: [
          {
            id: "v",
            workflow: "i2v",
            seconds: 8,
            status: "completed",
            prompt: "微风",
            seed: 1,
            created_at: "2026-11-03T10:00:00Z",
            error: null,
            inputs: [],
            outputs: [file],
          },
          {
            id: "p",
            workflow: "qwen",
            status: "completed",
            prompt: "换头",
            seed: 1,
            created_at: "2026-11-03T10:00:00Z",
            error: null,
            inputs: [],
            outputs: [
              { ...file, id: "image", name: "image.png", media_type: "image/png", duration: null },
            ],
          },
        ],
      });
    if (url === "/api/files/image/reuse")
      return Response.json({ ...file, id: "image", media_type: "image/png" });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  const view = render(<App />);
  expect(await screen.findByRole("link", { name: "下载视频 ↓" })).toHaveAttribute(
    "href",
    "/api/files/video?download=true",
  );
  const video = view.container.querySelector("video");
  expect(video).toHaveAttribute("controls");
  expect(video).toHaveAttribute("playsinline");
  expect(video).toHaveAttribute("src", "/api/files/video");
  expect(screen.getByText("成片时长 8 秒")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "用于图片编辑 →" })).toHaveLength(1);
  await userEvent.click(screen.getByRole("button", { name: "用于生成视频 →" }));
  expect(await screen.findByRole("img", { name: "输入图片" })).toHaveAttribute(
    "src",
    "/api/files/image",
  );
  expect(screen.getByRole("button", { name: "图生视频" })).toHaveAttribute("aria-pressed", "true");
});

it.each([undefined, 2, 8])(
  "视频未知提交刷新保留原参数（时长%s），旧缓存按5秒展示",
  async (seconds) => {
    const payload = {
      id: "pending-video",
      workflow: "i2v",
      prompt: "原始动作",
      aspect: "portrait",
      seed: 8,
      target_id: "saved-image",
      reference_id: null,
      fast: true,
      ...(seconds === undefined ? {} : { seconds }),
    };
    localStorage.setItem("studio-pending", JSON.stringify({ id: payload.id, payload }));
    const api = mockApi();
    render(<App />);
    await screen.findByText(new RegExp(`原任务：图生视频 · ${seconds ?? 5} 秒`));
    expect(
      api.mock.calls.some(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
    ).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "视频" }));
    await userEvent.click(screen.getByRole("button", { name: "图生视频" }));
    await userEvent.type(screen.getByLabelText("动作、镜头与声音描述"), "新动作");
    await userEvent.selectOptions(screen.getByLabelText("视频长度"), "7");
    expect(screen.getByRole("button", { name: "生成视频" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "重试原任务" }));
    await screen.findByText("排队中");
    const submit = api.mock.calls.find(
      ([url, options]) => url === "/api/jobs" && options?.method === "POST",
    );
    expect(JSON.parse(String(submit?.[1]?.body))).toEqual(payload);
  },
);

it("视频表单刷新恢复类型、图片、提示词与时长", async () => {
  const target = { id: "saved-image", name: "image.png", width: 100, height: 100, deleted: false };
  localStorage.setItem("studio-selection", JSON.stringify({ target, reference: null }));
  mockApi();
  const first = render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "视频" }));
  await userEvent.click(await screen.findByRole("button", { name: "图生视频" }));
  await userEvent.type(screen.getByLabelText("动作、镜头与声音描述"), "镜头向上移动");
  await userEvent.selectOptions(screen.getByLabelText("视频长度"), "8");
  first.unmount();
  render(<App />);
  expect(await screen.findByLabelText("动作、镜头与声音描述")).toHaveValue("镜头向上移动");
  expect(screen.getByLabelText("视频长度")).toHaveValue("8");
  expect(screen.getByRole("img", { name: "输入图片" })).toHaveAttribute(
    "src",
    "/api/files/saved-image",
  );
  expect(screen.getByRole("button", { name: "生成视频" })).toBeEnabled();
});

it.each([
  ["换头", 20],
  ["图片编辑", 40],
] as const)("%s 说明实际慢档步数为%d步", async (name, steps) => {
  mockApi();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  if (name === "换头") await userEvent.click(screen.getByRole("button", { name }));
  await userEvent.click(screen.getByText("高级设置"));
  expect(
    screen.getByLabelText(`快速模式 · Lightning 4 步（关闭后为 ${steps} 步慢档）`),
  ).toBeChecked();
});
it("状态未知作业可批量移除并提示输出待自动清理且不取消生成", async () => {
  const stuck: Job = {
    id: "stuck",
    workflow: "moss",
    status: "unknown",
    prompt: "卡住的作业",
    seed: 1,
    created_at: "2026-01-01",
    error: null,
    inputs: [],
    outputs: [],
  };
  let removed = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (url === "/api/jobs/delete") {
      removed = true;
      return Response.json({
        results: [{ id: "stuck", deleted: true, error: null, pending: true, file_results: [] }],
      });
    }
    return historyResponse({ jobs: removed ? [] : [stuck] });
  });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "全选当前页作业" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选作业（1）" }));
  expect(confirm).toHaveBeenCalledWith(
    expect.stringMatching(/不可恢复.*输入.*参考.*被其他作业引用的原图受保护.*不会取消.*自动清理/),
  );
  await waitFor(() => expect(screen.queryByText("卡住的作业")).not.toBeInTheDocument());
  expect(screen.getByText(/stuck：已移除，输出待自动清理/)).toBeInTheDocument();
});
it("作业批量部分失败保留失败选择，重试和单条删除均通过作业删除接口清输出", async () => {
  const base: Job = {
    id: "ok",
    workflow: "moss",
    status: "completed",
    prompt: "作业",
    seed: 1,
    created_at: "2026-01-01",
    error: null,
    inputs: [],
    outputs: [],
  };
  let jobs = [base, { ...base, id: "retry" }];
  let batch = 0;
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    if (url === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (url === "/api/jobs/delete") {
      batch++;
      jobs = jobs.filter((job) => job.id !== "ok");
      return Response.json({
        results: [
          { id: "ok", deleted: true, error: null },
          { id: "retry", deleted: false, error: "数据库暂忙" },
        ],
      });
    }
    if (url === "/api/jobs/retry" && options?.method === "DELETE") {
      jobs = [];
      return Response.json({ id: "retry", deleted: true, error: null });
    }
    if (url === "/api/jobs/active") return Response.json({ jobs: [] });
    return historyResponse({ jobs });
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("checkbox", { name: "勾选作业 ok" }));
  await userEvent.click(screen.getByRole("checkbox", { name: "勾选作业 retry" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选作业（2）" }));
  await screen.findByText(/数据库暂忙/);
  expect(screen.getByRole("checkbox", { name: "勾选作业 retry" })).toBeChecked();
  expect(batch).toBe(1);
  await userEvent.click(screen.getByRole("button", { name: "删除作业" }));
  await waitFor(() =>
    expect(screen.queryByRole("checkbox", { name: "勾选作业 retry" })).not.toBeInTheDocument(),
  );
  expect(api.mock.calls.some(([url]) => String(url).endsWith("/files"))).toBe(false);
});
it("刷新最新记录替换同页内容后取消不可见作业的选择", async () => {
  const base: Job = {
    id: "first",
    workflow: "moss",
    status: "completed",
    prompt: "当前作品",
    seed: 1,
    created_at: "2026-01-01",
    error: null,
    inputs: [],
    outputs: [],
  };
  let changed = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (url === "/api/jobs/active") return Response.json({ jobs: [] });
    return historyResponse({ jobs: [{ ...base, id: changed ? "second" : "first" }] });
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("checkbox", { name: "勾选作业 first" }));
  changed = true;
  await userEvent.click(screen.getByRole("button", { name: "刷新最新记录" }));
  await screen.findByRole("checkbox", { name: "勾选作业 second" });
  expect(screen.getByRole("button", { name: "删除所选作业（0）" })).toBeDisabled();
});
it("删除作业部分输出失败时保留Prompt和选择，同步成功文件失效且保留上传参考", async () => {
  const output = {
    id: "output",
    name: "生成图.png",
    width: 32,
    height: 32,
    deleted: false,
    media_type: "image/png" as const,
  };
  const video = { ...output, id: "video", name: "视频.mp4", media_type: "video/mp4" as const };
  const input = { ...output, id: "input", name: "上传参考.png" };
  const job: Job = {
    id: "partial",
    workflow: "moss",
    status: "completed",
    prompt: "保留的Prompt",
    seed: 1,
    created_at: "2026-01-01",
    error: null,
    inputs: [input],
    outputs: [output, video],
  };
  localStorage.setItem("studio-selection", JSON.stringify({ target: output, reference: input }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    if (url === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (url === "/api/jobs/partial" && options?.method === "DELETE")
      return Response.json({
        id: job.id,
        deleted: false,
        pending: false,
        error: "输出未清完",
        file_results: [
          { id: output.id, deleted: true, error: null },
          { id: video.id, deleted: false, error: "文件权限不足" },
        ],
      });
    if (url === "/api/jobs/active") return Response.json({ jobs: [] });
    return historyResponse({ jobs: [job] });
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("checkbox", { name: "勾选作业 partial" }));
  await userEvent.click(screen.getByRole("button", { name: "删除作业" }));
  await screen.findByText(/输出未清完/);
  expect(screen.getByText(/文件权限不足/)).toBeInTheDocument();
  expect(screen.getByText("保留的Prompt")).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "勾选作业 partial" })).toBeChecked();
  expect(screen.queryByRole("img", { name: "底图" })).not.toBeInTheDocument();
  expect(screen.queryByRole("img", { name: "保留的Prompt" })).not.toBeInTheDocument();
  expect(screen.getByRole("img", { name: "身份参考" })).toHaveAttribute("src", "/api/files/input");
  expect(screen.getByLabelText("保留的Prompt")).toHaveAttribute("src", "/api/files/video");
});
it("批量删除区分已清完和运行中待清理作业，清除成功输出引用", async () => {
  const output = { id: "output", name: "生成图.png", width: 32, height: 32, deleted: false };
  const input = { ...output, id: "input", name: "输入.png" };
  const base: Job = {
    id: "done",
    workflow: "moss",
    status: "completed",
    prompt: "完成作品",
    seed: 1,
    created_at: "2026-01-01",
    error: null,
    inputs: [input],
    outputs: [output],
  };
  let removed = false;
  localStorage.setItem("studio-selection", JSON.stringify({ target: output, reference: input }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (url === "/api/jobs/delete") {
      removed = true;
      return Response.json({
        results: [
          {
            id: "done",
            deleted: true,
            pending: false,
            error: null,
            file_results: [{ id: output.id, deleted: true, error: null }],
          },
          { id: "active", deleted: true, pending: true, error: null, file_results: [] },
        ],
      });
    }
    if (url === "/api/jobs/active") return Response.json({ jobs: [] });
    return historyResponse({
      jobs: removed
        ? []
        : [base, { ...base, id: "active", status: "running", prompt: "运行作品", outputs: [] }],
    });
  });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "全选当前页作业" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选作业（2）" }));
  await waitFor(() => expect(screen.queryByText("完成作品")).not.toBeInTheDocument());
  expect(screen.getByText(/done：已删除，生成输出已清理/)).toBeInTheDocument();
  expect(screen.getByText(/active：已移除，输出待自动清理/)).toBeInTheDocument();
  expect(confirm).toHaveBeenCalledWith(
    expect.stringMatching(/不可恢复.*输入.*参考.*被其他作业引用的原图受保护.*不会取消.*自动清理/),
  );
  expect(screen.queryByRole("img", { name: "底图" })).not.toBeInTheDocument();
  expect(screen.getByRole("img", { name: "身份参考" })).toHaveAttribute("src", "/api/files/input");
});

it("旧H3草稿不再恢复原生扩写且保留统一优化入口", async () => {
  mockApi();
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({
      workflow: "h3_image",
      prompt: "猫",
      enhance: true,
      aspect: "portrait",
      seed: "43",
      fast: false,
      seconds: 2,
    }),
  );
  render(<App />);
  await userEvent.click(await screen.findByText("高级设置"));
  expect(screen.queryByLabelText("提示词扩写")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "优化画面描述 Prompt" })).toBeInTheDocument();
  await waitFor(() =>
    expect(JSON.parse(localStorage.getItem("studio-draft") ?? "{}")).not.toHaveProperty("enhance"),
  );
  await userEvent.click(screen.getByRole("button", { name: "图片编辑" }));
  await userEvent.selectOptions(screen.getByLabelText("编辑模型"), "h3_image");
  expect(screen.queryByLabelText("提示词扩写")).not.toBeInTheDocument();
});

it("离开上传页面会中止请求，迟到响应不写入素材", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let signal: AbortSignal | null | undefined;
  let finish: ((response: Response) => void) | undefined;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files" && options?.method === "POST") {
      signal = options.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    }
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(await screen.findByRole("button", { name: "换头" }));
  await userEvent.upload(
    screen.getByLabelText(/底图/, { selector: "input" }),
    new File(["a"], "a.jpg", { type: "image/jpeg" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "资产库" }));
  expect(signal?.aborted).toBe(true);
  await act(async () => finish?.(Response.json({ id: "late" })));
  expect(JSON.parse(localStorage.getItem("studio-selection") ?? "{}").target?.id).not.toBe("late");
});

it("主站提供手机离线视频转MP3的可发现入口", async () => {
  mockApi();
  render(<App />);
  expect(await screen.findByRole("link", { name: "手机离线工具 · 视频转 MP3 ↗" })).toHaveAttribute(
    "href",
    "/?tool=video-mp3",
  );
});

it.each(["h3_image", "moss"])(
  "图片入口聚合生图模型，%s 换头独立选择并隐藏千问加速",
  async (model) => {
    mockApi();
    const target = { id: "target", name: "target.png", width: 512, height: 512, deleted: false };
    const reference = { ...target, id: "reference" };
    localStorage.setItem("studio-selection", JSON.stringify({ target, reference }));
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "图片生图" }));
    await userEvent.selectOptions(screen.getByLabelText("生图模型"), "z_image");
    await userEvent.type(screen.getByLabelText("画面描述"), "雪山上的红狐");
    await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
    const generated = vi
      .mocked(fetch)
      .mock.calls.find(
        ([url, options]) => String(url) === "/api/jobs" && options?.method === "POST",
      );
    expect(JSON.parse(String(generated?.[1]?.body))).toMatchObject({
      workflow: "z_image",
      target_id: null,
      reference_id: null,
    });
    await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
    await userEvent.click(screen.getByRole("button", { name: "换头" }));
    await userEvent.selectOptions(screen.getByLabelText("换头模型"), model);
    expect(screen.queryByLabelText(/快速模式/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "开始换头" }));
    const submissions = vi
      .mocked(fetch)
      .mock.calls.filter(
        ([url, options]) => String(url) === "/api/jobs" && options?.method === "POST",
      );
    expect(JSON.parse(String(submissions.at(-1)?.[1]?.body))).toMatchObject({
      workflow: "qwen",
      edit_model: model,
      fast: false,
      prompt: "",
      target_id: "target",
      reference_id: "reference",
    });
  },
);

it("三类图片工作流各自保留模型，刷新后恢复生图模型", async () => {
  mockApi();
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({
      workflow: "i2i",
      edit_model: "moss",
      generation_model: "z_image",
      head_swap_model: "h3_image",
      prompt: "portrait",
      aspect: "portrait",
      seed: "54",
      fast: true,
      seconds: 5,
    }),
  );
  const view = render(<App />);
  expect(await screen.findByLabelText("编辑模型")).toHaveValue("moss");
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(screen.getByRole("button", { name: "换头" }));
  expect(screen.getByLabelText("换头模型")).toHaveValue("h3_image");
  await userEvent.click(screen.getByRole("button", { name: "图片生图" }));
  expect(screen.getByLabelText("生图模型")).toHaveValue("z_image");
  view.unmount();
  render(<App />);
  expect(await screen.findByLabelText("生图模型")).toHaveValue("z_image");
  await userEvent.click(screen.getByRole("button", { name: "图片编辑" }));
  expect(screen.getByLabelText("编辑模型")).toHaveValue("moss");
});

it("人物身份参考提交独立画幅且不携带隐藏的第二张参考图，并恢复草稿", async () => {
  const api = mockApi();
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "person", name: "person.png", width: 512, height: 768, deleted: false },
      reference: { id: "old-reference", name: "old.png", width: 512, height: 768, deleted: false },
    }),
  );
  const view = render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(screen.getByRole("button", { name: "人脸参考" }));
  expect(screen.getByLabelText("人物照片")).toBeInTheDocument();
  expect(screen.queryByLabelText("参考图片（可选）")).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("新画面比例"), "landscape");
  await userEvent.type(screen.getByLabelText("新画面描述"), "A person in a cafe");
  await userEvent.click(screen.getByRole("button", { name: "开始编辑" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    workflow: "i2i",
    edit_task: "identity",
    target_id: "person",
    reference_id: null,
    aspect: "landscape",
    prompt: "A person in a cafe",
  });
  view.unmount();
  render(<App />);
  expect(await screen.findByRole("button", { name: "人脸参考" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(screen.getByLabelText("新画面比例")).toHaveValue("landscape");
});

it.each(["moss", "sensenova"] as const)(
  "%s 人脸参考历史可恢复人物照片、模型、场景与画幅",
  async (model) => {
    const api = mockApi();
    const fallback = api.getMockImplementation();
    api.mockImplementation(async (url, options) => {
      if (String(url).startsWith("/api/jobs?") || url === "/api/jobs")
        return historyResponse({
          jobs: [
            {
              id: "identity-history",
              workflow: "i2i",
              edit_task: "identity",
              edit_model: model,
              self_correction: model === "sensenova",
              prompt: "An astronaut on Mars",
              aspect: "landscape",
              seed: 73,
              fast: false,
              status: "completed",
              error: null,
              created_at: "2026-11-23",
              inputs: [
                { id: "person", name: "person.png", width: 512, height: 768, deleted: false },
              ],
              outputs: [],
            },
          ],
        });
      return fallback?.(url, options) as Promise<Response>;
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "全部工作" }));
    await userEvent.click(await screen.findByRole("button", { name: "复用人脸参考参数" }));
    expect(screen.getByRole("button", { name: "人脸参考" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByLabelText("新画面描述")).toHaveValue("An astronaut on Mars");
    expect(screen.getByLabelText("编辑模型")).toHaveValue(model);
    if (model === "sensenova") expect(screen.getByLabelText(/自修正/)).toBeChecked();
    expect(screen.getByLabelText("新画面比例")).toHaveValue("landscape");
    expect(screen.getByRole("img", { name: "人物照片" })).toHaveAttribute(
      "src",
      "/api/files/person",
    );
  },
);

it.each(["qwen", "i2i"] as const)(
  "双图旧历史 %s 不提供按数组顺序恢复角色的参数复用",
  async (workflow) => {
    const api = mockApi();
    const fallback = api.getMockImplementation();
    api.mockImplementation(async (url, options) => {
      if (String(url).startsWith("/api/jobs?") || url === "/api/jobs")
        return historyResponse({
          jobs: [
            {
              id: "legacy-two-images",
              workflow,
              prompt: "legacy images",
              seed: 1,
              status: "completed",
              error: null,
              created_at: "2026-11-23",
              inputs: [
                { id: "reference-first", name: "ref.png", width: 512, height: 768, deleted: false },
                { id: "target-second", name: "base.png", width: 512, height: 768, deleted: false },
              ],
              outputs: [],
            },
          ],
        });
      return fallback?.(url, options) as Promise<Response>;
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "全部工作" }));
    await screen.findByText("legacy images");
    expect(screen.queryByRole("button", { name: /复用.*参数/ })).not.toBeInTheDocument();
  },
);

it("图片生图与人脸参考提供同样九档成对比例，提交新比例并恢复草稿", async () => {
  const api = mockApi();
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "portrait", name: "portrait.png", width: 512, height: 768, deleted: false },
      reference: null,
    }),
  );
  const view = render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片生图" }));
  const generation = await screen.findByLabelText("画面比例");
  const expected = ["square", "portrait", "4:3", "2:3", "3:2", "9:16", "landscape", "9:21", "21:9"];
  expect(Array.from((generation as HTMLSelectElement).options, (option) => option.value)).toEqual(
    expected,
  );
  await userEvent.selectOptions(generation, "9:16");
  await userEvent.click(screen.getByRole("button", { name: "图片编辑" }));
  await userEvent.click(screen.getByRole("button", { name: "人脸参考" }));
  const identity = screen.getByLabelText("新画面比例");
  expect(Array.from((identity as HTMLSelectElement).options, (option) => option.value)).toEqual(
    expected,
  );
  expect(identity).toHaveValue("9:16");
  await userEvent.type(screen.getByLabelText("新画面描述"), "A person in a cafe");
  await userEvent.click(screen.getByRole("button", { name: "开始编辑" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    workflow: "i2i",
    edit_task: "identity",
    aspect: "9:16",
  });
  view.unmount();
  render(<App />);
  expect(await screen.findByLabelText("新画面比例")).toHaveValue("9:16");
});

it("SenseNova 生图默认快速且关闭自修正，草稿恢复并提交对应参数", async () => {
  const api = mockApi();
  const view = render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片生图" }));
  await userEvent.selectOptions(screen.getByLabelText("生图模型"), "sensenova");
  await userEvent.type(screen.getByLabelText("画面描述"), "文字海报");
  expect(screen.getByLabelText(/自修正/)).not.toBeChecked();
  await userEvent.click(screen.getByLabelText(/自修正/));
  await userEvent.click(screen.getByText("高级设置"));
  expect(screen.getByLabelText(/快速模式/)).toBeChecked();
  await userEvent.click(screen.getByLabelText(/快速模式/));
  view.unmount();
  render(<App />);
  expect(await screen.findByLabelText("生图模型")).toHaveValue("sensenova");
  expect(screen.getByLabelText(/自修正/)).toBeChecked();
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    workflow: "sensenova",
    fast: false,
    self_correction: true,
    target_id: null,
    reference_id: null,
  });
});

it.each(["自定义编辑", "人脸参考"])("SenseNova %s 支持自修正及快速模式", async (task) => {
  const api = mockApi();
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "person", name: "person.png", width: 512, height: 768, deleted: false },
      reference: {
        id: "reference",
        name: "reference.png",
        width: 512,
        height: 768,
        deleted: false,
      },
    }),
  );
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片编辑" }));
  await userEvent.click(screen.getByRole("button", { name: task }));
  await userEvent.selectOptions(screen.getByLabelText("编辑模型"), "sensenova");
  await userEvent.type(
    screen.getByLabelText(task === "自定义编辑" ? "编辑指令" : "新画面描述"),
    "新的画面",
  );
  expect(screen.getByLabelText(/自修正/)).not.toBeChecked();
  await userEvent.click(screen.getByLabelText(/自修正/));
  await userEvent.click(screen.getByRole("button", { name: "开始编辑" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    workflow: "i2i",
    edit_model: "sensenova",
    edit_task: task === "自定义编辑" ? "edit" : "identity",
    fast: true,
    self_correction: true,
    target_id: "person",
    reference_id: task === "自定义编辑" ? "reference" : null,
  });
});

it("离开 SenseNova 不携带自修正参数且不扩展换头模型", async () => {
  const api = mockApi();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "图片生图" }));
  await userEvent.selectOptions(screen.getByLabelText("生图模型"), "sensenova");
  await userEvent.click(screen.getByLabelText(/自修正/));
  await userEvent.selectOptions(screen.getByLabelText("生图模型"), "moss");
  expect(screen.queryByLabelText(/自修正/)).not.toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("画面描述"), "海报");
  await userEvent.click(screen.getByRole("button", { name: "开始生成" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).not.toHaveProperty("self_correction");
  await userEvent.click(screen.getByRole("button", { name: "图片编辑" }));
  await userEvent.click(screen.getByRole("button", { name: "换头" }));
  expect(screen.getByLabelText("换头模型").querySelector('option[value="sensenova"]')).toBeNull();
});

it.each(["sensenova", "i2i"])("SenseNova 待确认 %s 重试保留原自修正与速度", async (workflow) => {
  const api = mockApi();
  const payload = {
    id: "pending-sensenova",
    workflow,
    ...(workflow === "i2i" ? { edit_model: "sensenova" } : {}),
    prompt: "原始画面",
    target_id: workflow === "i2i" ? "portrait" : null,
    reference_id: null,
    seed: 42,
    aspect: "portrait",
    fast: false,
    self_correction: true,
  };
  localStorage.setItem("studio-pending", JSON.stringify({ id: payload.id, payload }));
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "重试原任务" }));
  await screen.findByText("排队中");
  const call = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(call?.[1]?.body))).toEqual(payload);
});

it.each(["sensenova", "i2i"])("SenseNova %s 优化 Prompt 使用正确模型", async (workflow) => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  api.mockImplementation(async (url, options) => {
    if (url === "/api/prompts/capabilities")
      return Response.json({ available: true, vision_available: true });
    if (url === "/api/prompts/optimize") return Response.json({ text: "新的描述", model: "llm" });
    return fallback?.(url, options) as Promise<Response>;
  });
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({ workflow, edit_model: "sensenova", prompt: "原始描述" }),
  );
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "person", name: "person.png", width: 512, height: 768, deleted: false },
      reference: null,
    }),
  );
  render(<App />);
  await userEvent.click(
    await screen.findByRole("button", {
      name: workflow === "i2i" ? "优化编辑指令 Prompt" : "优化画面描述 Prompt",
    }),
  );
  await screen.findByLabelText(workflow === "i2i" ? "编辑指令优化候选" : "画面描述优化候选");
  const call = api.mock.calls.find(([url]) => url === "/api/prompts/optimize");
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    model: "sensenova",
    task: workflow === "i2i" ? "edit" : "image",
  });
});

it("Sulphur 图生视频从网站提交2秒，展示结果并复用模型", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  let created: Job | null = null;
  api.mockImplementation(async (url, options) => {
    if (url === "/api/video/capabilities")
      return Response.json({ models: [{ id: "sulphur3_int8", available: true }] });
    if (url === "/api/jobs" && options?.method === "POST") {
      created = {
        ...JSON.parse(String(options.body)),
        status: "completed",
        video_steps: 20,
        inputs: [{ id: "picture", name: "first.png", width: 1024, height: 576, deleted: false }],
        outputs: [
          {
            id: "sulphur-output",
            name: "result.mp4",
            media_type: "video/mp4",
            width: 1024,
            height: 576,
            deleted: false,
          },
        ],
        created_at: "2026-11-27",
        error: null,
      } as Job;
      return Response.json(created);
    }
    if (created && (url === "/api/jobs" || String(url).startsWith("/api/jobs?")))
      return historyResponse({ jobs: [created] });
    return fallback?.(url, options) as Promise<Response>;
  });
  localStorage.setItem(
    "studio-draft",
    JSON.stringify({
      workflow: "i2v",
      video_model: "sulphur3_int8",
      video_steps: 6,
      prompt: "clap",
      aspect: "landscape",
      seed: "42",
      seconds: 2,
    }),
  );
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({
      target: { id: "picture", name: "first.png", width: 1024, height: 576, deleted: false },
      reference: null,
    }),
  );
  render(<App />);
  const submit = await screen.findByRole("button", { name: "生成视频" });
  await waitFor(() => expect(submit).toBeEnabled());
  expect(screen.queryByLabelText("Flash采样步数")).not.toBeInTheDocument();
  await userEvent.click(submit);
  expect(await screen.findByRole("link", { name: "下载视频 ↓" })).toHaveAttribute(
    "href",
    "/api/files/sulphur-output?download=true",
  );
  const sent = api.mock.calls.find(
    ([url, options]) => url === "/api/jobs" && options?.method === "POST",
  );
  expect(JSON.parse(String(sent?.[1]?.body))).toMatchObject({
    workflow: "i2v",
    video_model: "sulphur3_int8",
    seconds: 2,
    seed: 42,
  });
  expect(JSON.parse(String(sent?.[1]?.body))).not.toHaveProperty("video_steps");
  await userEvent.click(screen.getByRole("button", { name: "复用视频参数" }));
  expect(screen.getByLabelText("视频模型")).toHaveValue("sulphur3_int8");
  expect(screen.getByLabelText("视频长度")).toHaveValue("2");
});
