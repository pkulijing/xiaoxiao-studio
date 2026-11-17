import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ModelServices } from "./ModelServices";

const settings = {
  provider: "openrouter",
  model: "openrouter/free",
  policy: "free_first",
  fallback: "deepseek/deepseek-v4.1-flash-1017",
  key_configured: false,
  legacy_available: true,
  vision: true,
  paid_model: "deepseek/deepseek-v4.1-flash-1017",
};
const free = {
  id: "example/new:free",
  name: "新免费模型",
  free_candidate: true,
  stealth_status: "candidate",
  stealth_evidence: ["名称包含 stealth"],
  pricing: { prompt: "0", completion: "0" },
  context_length: 32000,
  architecture: { input_modalities: ["text", "image"], output_modalities: ["text"] },
  supported_parameters: ["response_format"],
  created: 1794873600,
  first_seen: "2026-11-17T00:00:00Z",
  last_seen: "2026-11-17T00:00:00Z",
};
const snapshot = {
  settings,
  catalogue: {
    reports: [free],
    free_candidates: [free],
    stealth_candidates: [free],
    events: [],
    counts: { total: 1, free: 1, stealth: 1 },
    checked_at: "2026-11-17T00:00:00Z",
    error: null,
    refreshing: false,
    stale: false,
  },
  trials: [],
};
afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});

it("旧渠道首次配置默认准备迁移OpenRouter，填Key保存即切换", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json(
      String(url).endsWith("/settings")
        ? { settings: { ...settings, key_configured: true } }
        : {
            ...snapshot,
            settings: {
              ...settings,
              provider: "legacy",
              model: "old-model",
              policy: "legacy",
              fallback: null,
            },
          },
    ),
  );
  render(<ModelServices csrf="csrf" />);
  await screen.findByText("当前生效：原 LLM 服务");
  expect(screen.getByLabelText("默认渠道")).toHaveValue("openrouter");
  expect(screen.getByLabelText("OpenRouter 主模型")).toHaveValue("openrouter/free");
  expect(screen.getByText(/选择尚未保存/)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("OpenRouter API Key"), "sk-migration-fixture");
  await userEvent.click(screen.getByRole("button", { name: "保存并应用" }));
  await screen.findByText("当前生效：OpenRouter");
  const call = fetch.mock.calls.find(([url]) => String(url).endsWith("/settings"));
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    provider: "openrouter",
    policy: "free_first",
    model: "openrouter/free",
  });
});

it("渲染模型目录并保存密钥，空输入保留；使用CSRF和开发来源", async () => {
  sessionStorage.setItem("minimax.origin", "development");
  const fetch = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (url) =>
      Response.json(
        String(url).endsWith("/settings")
          ? { settings: { ...settings, key_configured: true } }
          : snapshot,
      ),
    );
  render(<ModelServices csrf="csrf" />);
  await screen.findByRole("link", { name: "新免费模型" });
  const key = screen.getByLabelText("OpenRouter API Key");
  expect(key).toHaveAttribute("type", "password");
  await userEvent.type(key, "sk-fixture-only");
  await userEvent.click(screen.getByRole("button", { name: "保存并应用" }));
  await waitFor(() => expect(key).toHaveValue(""));
  expect(screen.getByText("Key 已配置")).toBeInTheDocument();
  expect(localStorage.getItem("OPENROUTER_API_KEY")).toBeNull();
  const call = fetch.mock.calls.find(([url]) => String(url).endsWith("/settings"));
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    api_key: "sk-fixture-only",
    model: "openrouter/free",
    policy: "free_first",
  });
  expect(new Headers(call?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf");
  expect(new Headers(call?.[1]?.headers).get("X-MiniMax-Origin")).toBe("development");
  expect(String(fetch.mock.calls[0][0])).toContain("origin=development");
  await userEvent.click(screen.getByRole("button", { name: "保存并应用" }));
  expect(JSON.parse(String(fetch.mock.calls.at(-1)?.[1]?.body)).api_key).toBe("");
});

it("筛选匿名、选用候选，并明确显示尚未保存", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(snapshot));
  render(<ModelServices csrf="csrf" />);
  await screen.findByRole("link", { name: "新免费模型" });
  await userEvent.click(screen.getByLabelText("仅匿名候选"));
  expect(screen.getByText("名称包含 stealth")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "选择为主模型" }));
  expect(screen.getByLabelText("OpenRouter 主模型")).toHaveValue(free.id);
  expect(screen.getByText(/选择尚未保存/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "新免费模型" })).toHaveAttribute(
    "href",
    "https://openrouter.ai/example/new%3Afree",
  );
});

it("检查已保存连接，试用展示实际模型和未知费用", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (String(url).endsWith("/check")) return Response.json({ available: true, error: null });
    if (String(url).endsWith("/try"))
      return Response.json({
        id: "trial",
        origin: "user",
        prompt: "你好",
        text: "测试回复",
        status: "completed",
        created_at: "2026-11-17T01:00:00Z",
        error: null,
        usage: {
          model: "actual/free-model",
          requested_model: "openrouter/free",
          fallback: false,
          cost_usd: null,
          elapsed_seconds: 1.2,
          completion_tokens: 8,
        },
      });
    return Response.json({ ...snapshot, settings: { ...settings, key_configured: true } });
  });
  render(<ModelServices csrf="csrf" />);
  await screen.findByText("Key 已配置");
  await userEvent.click(screen.getByRole("button", { name: "检查已保存的连接" }));
  await screen.findByText("连接检查通过");
  await userEvent.type(screen.getByLabelText("试用文本"), "你好");
  await userEvent.click(screen.getByRole("button", { name: "发送试用" }));
  await screen.findByText("测试回复");
  expect(screen.getByText("actual/free-model")).toBeInTheDocument();
  expect(screen.getByText("费用未知")).toBeInTheDocument();
  expect(screen.getByText("未发生付费回退")).toBeInTheDocument();
  expect(
    JSON.parse(String(fetch.mock.calls.find(([url]) => String(url).endsWith("/try"))?.[1]?.body)),
  ).toEqual({ prompt: "你好" });
});

it("保存返回时保留用户在等待期间新编辑的选择和密钥", async () => {
  let resolveSave: (response: Response) => void = () => {};
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).endsWith("/settings")
      ? new Promise<Response>((resolve) => {
          resolveSave = resolve;
        })
      : Response.json(snapshot),
  );
  render(<ModelServices csrf="csrf" />);
  await screen.findByRole("link", { name: "新免费模型" });
  const key = screen.getByLabelText("OpenRouter API Key");
  await userEvent.type(key, "first-key");
  await userEvent.click(screen.getByRole("button", { name: "保存并应用" }));
  await userEvent.clear(key);
  await userEvent.type(key, "new-edit");
  await userEvent.selectOptions(screen.getByLabelText("回退策略"), "free_only");
  await act(async () =>
    resolveSave(Response.json({ settings: { ...settings, key_configured: true } })),
  );
  expect(key).toHaveValue("new-edit");
  expect(screen.getByLabelText("回退策略")).toHaveValue("free_only");
});

it("目录刷新失败保留旧模型并显示过期状态", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json(
      String(url).endsWith("/refresh")
        ? { catalogue: { ...snapshot.catalogue, stale: true, error: "目录连接失败" } }
        : snapshot,
    ),
  );
  render(<ModelServices csrf="csrf" />);
  await screen.findByRole("link", { name: "新免费模型" });
  await userEvent.click(screen.getByRole("button", { name: "刷新模型目录" }));
  await screen.findByText("目录连接失败");
  expect(screen.getByRole("link", { name: "新免费模型" })).toBeInTheDocument();
  expect(screen.getByText(/缓存已过期/)).toBeInTheDocument();
});

it("卸载中止读取和提交请求，重新挂载不复用旧响应", async () => {
  const signals: AbortSignal[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, options) => {
    if (options?.signal) signals.push(options.signal);
    return Response.json(snapshot);
  });
  const view = render(<ModelServices csrf="csrf" />);
  await screen.findByRole("link", { name: "新免费模型" });
  view.unmount();
  expect(signals[0].aborted).toBe(true);
  render(<ModelServices csrf="csrf" />);
  await screen.findByRole("link", { name: "新免费模型" });
  expect(signals.at(-1)?.aborted).toBe(false);
});

it("目录刷新期间轮询，完成后停止，并在卸载时取消待处理提交", async () => {
  vi.useFakeTimers();
  const signals: AbortSignal[] = [];
  let loads = 0;
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    if (options?.signal) signals.push(options.signal);
    if (String(url).endsWith("/settings")) return new Promise<Response>(() => {});
    loads += 1;
    return Response.json({
      ...snapshot,
      catalogue: { ...snapshot.catalogue, refreshing: loads === 1 },
    });
  });
  try {
    const view = render(<ModelServices csrf="csrf" />);
    await act(async () => {});
    expect(screen.getByRole("button", { name: "正在刷新…" })).toBeDisabled();
    await act(async () => vi.advanceTimersByTimeAsync(1200));
    expect(screen.getByRole("button", { name: "刷新模型目录" })).toBeEnabled();
    await act(async () => vi.advanceTimersByTimeAsync(5000));
    expect(fetch).toHaveBeenCalledTimes(2);
    await act(async () => screen.getByRole("button", { name: "保存并应用" }).click());
    expect(signals.at(-1)?.aborted).toBe(false);
    view.unmount();
    expect(signals.at(-1)?.aborted).toBe(true);
  } finally {
    vi.useRealTimers();
  }
});
