import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import type { Job } from "./api";

afterEach(() => vi.restoreAllMocks());
beforeEach(() => localStorage.clear());
function mockApi(authenticated = true) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    const path = String(url);
    if (path === "/api/session" || path === "/api/login")
      return Response.json({
        authenticated: path === "/api/login" || authenticated,
        csrf_token: "csrf",
      });
    if (path === "/api/health") return Response.json({ comfy_available: true, message: "已连接" });
    if (path === "/api/jobs" && options?.method === "POST")
      return Response.json({
        ...JSON.parse(String(options.body)),
        status: "queued",
        inputs: [],
        outputs: [],
        created_at: "2026-11-03T10:00:00Z",
        error: null,
      });
    if (path === "/api/jobs") return Response.json({ jobs: [] });
    if (path === "/api/files") return Response.json({ files: [] });
    return Response.json({ detail: "unexpected" }, { status: 400 });
  });
}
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
      return Response.json({
        ...JSON.parse(String(options.body)),
        status: "queued",
        inputs: [],
        outputs: [],
        created_at: "2026-11-03T10:00:00Z",
        error: null,
      });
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
    screen.getByLabelText(/底图/),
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
it.each([400, 404, 409, 422])("未知提交重试遇到%s，只有查询成功无同ID才释放", async (status) => {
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
    api.mock.calls.filter(([url, options]) => url === "/api/jobs" && !options?.method).length,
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
    let getCount = 0;
    api.mockImplementation(async (url, options) => {
      if (url === "/api/jobs" && options?.method === "POST")
        return Response.json({ detail: "图片不存在" }, { status: 404 });
      if (url === "/api/jobs" && !options?.method && ++getCount > 1) {
        if (scenario === "network") throw new TypeError("网络中断");
        if (scenario === "unauthorized")
          return Response.json({ detail: "请重新登录" }, { status: 401 });
        if (scenario === "server") return Response.json({ detail: "内部错误" }, { status: 500 });
        return Response.json({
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
      }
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
      else await screen.findByText("图片不存在");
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
it("上传选图刷新后恢复并可清除引用中的选择，同时显示未使用上传", async () => {
  const api = mockApi();
  const fallback = api.getMockImplementation();
  const file = { id: "orphan", name: "phone.jpg", width: 100, height: 100, deleted: false };
  api.mockImplementation(async (url, options) => {
    if (url === "/api/files")
      return Response.json(options?.method === "POST" ? file : { files: [file] });
    if (url === "/api/files/orphan/delete")
      return Response.json({ detail: "图片已被任务引用" }, { status: 409 });
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  const first = render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "千问换头" }));
  await userEvent.upload(
    screen.getByLabelText(/底图/),
    new File(["jpg"], "phone.jpg", { type: "image/jpeg" }),
  );
  await screen.findByRole("img", { name: "底图" });
  first.unmount();
  render(<App />);
  expect(await screen.findByRole("img", { name: "底图" })).toHaveAttribute(
    "src",
    "/api/files/orphan",
  );
  await userEvent.click(screen.getByRole("button", { name: "移除并删除上传副本" }));
  await waitFor(() => expect(screen.queryByRole("img", { name: "底图" })).not.toBeInTheDocument());
  expect(screen.getByText(/副本请在关联任务中清理/)).toBeInTheDocument();
  expect(screen.getByText("未使用上传")).toBeInTheDocument();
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
    if (url === "/api/jobs") return Response.json({ detail: "请重新登录" }, { status: 401 });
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
it("任务列表确认原 ID 后解除待核对状态且不重复提交", async () => {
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
    if (url === "/api/jobs")
      return Response.json({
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
  expect(
    api.mock.calls.some(([url, options]) => url === "/api/jobs" && options?.method === "POST"),
  ).toBe(false);
});
it("登录成功后显示工作流，缺少双图不能提交换头", async () => {
  mockApi(false);
  render(<App />);
  await userEvent.type(await screen.findByLabelText("访问口令"), "password");
  await userEvent.click(screen.getByRole("button", { name: "进入画室" }));
  await userEvent.click(await screen.findByRole("button", { name: "千问换头" }));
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
    if (url === "/api/jobs") return Response.json({ jobs: [job] });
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
it("上传双图后换头使用独立 ID，提交成功清空表单", async () => {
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
  await userEvent.click(await screen.findByRole("button", { name: "千问换头" }));
  await userEvent.upload(
    screen.getByLabelText(/底图/),
    new File(["jpg"], "phone.jpg", { type: "image/jpeg" }),
  );
  await userEvent.upload(
    screen.getByLabelText(/身份参考/),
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
    target_id: "input-1",
    reference_id: "input-2",
    fast: true,
  });
  expect(screen.getByRole("button", { name: "开始换头" })).toBeDisabled();
});
it("HEIC 明确报错且不向电脑上传", async () => {
  const api = mockApi();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "千问换头" }));
  const user = userEvent.setup({ applyAccept: false });
  await user.upload(
    screen.getByLabelText(/底图/),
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
  const query = api.mock.calls.find(([url, options]) => url === "/api/jobs" && !options?.method);
  view.unmount();
  expect(clear).toHaveBeenCalled();
  expect(query?.[1]?.signal?.aborted).toBe(true);
});
