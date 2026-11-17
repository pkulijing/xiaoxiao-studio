import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { OriginProvider, useOriginScope } from "./OriginScope";
import { ResultNaming } from "./ResultNaming";

afterEach(() => vi.restoreAllMocks());

it("同来源刷新取消补名请求后恢复按钮，旧请求结束不改变新状态", async () => {
  const status = {
    total: 1,
    titled: 0,
    pending: 0,
    fallback: 1,
    without_prompt: 0,
    available: true,
  };
  let finishRetry: (response: Response) => void = () => {};
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).endsWith("/retry")
      ? new Promise<Response>((resolve) => {
          finishRetry = resolve;
        })
      : Response.json(status),
  );
  const changed = vi.fn();
  const view = render(<ResultNaming csrf="csrf" revision={0} onChanged={changed} />);
  await userEvent.click(await screen.findByRole("button", { name: "补全结果名称" }));
  expect(screen.getByRole("button", { name: "正在安排补名…" })).toBeDisabled();
  const retrySignal = api.mock.calls.find(([url]) => String(url).endsWith("/retry"))?.[1]?.signal;
  view.rerender(<ResultNaming csrf="csrf" revision={1} onChanged={changed} />);
  await waitFor(() => expect(screen.getByRole("button", { name: "补全结果名称" })).toBeEnabled());
  expect(retrySignal?.aborted).toBe(true);
  await act(async () => finishRetry(Response.json({ ...status, total: 99 })));
  expect(screen.queryByText(/共 99 个结果/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "补全结果名称" })).toBeEnabled();
});

it("切换来源重置命名状态，重试只处理当前范围且丢弃旧范围迟到结果", async () => {
  const status = (total: number) => ({
    total,
    titled: 0,
    pending: 0,
    fallback: total,
    without_prompt: 0,
    available: true,
  });
  let finishOld: (response: Response) => void = () => {};
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = new URL(String(url), "http://test");
    if (path.pathname.endsWith("/retry") && !path.searchParams.has("origin"))
      return new Promise<Response>((resolve) => {
        finishOld = resolve;
      });
    return Response.json(status(path.searchParams.get("origin") === "development" ? 3 : 5));
  });
  function Harness() {
    const { setOrigin } = useOriginScope();
    return (
      <>
        <button type="button" onClick={() => setOrigin("development")}>
          切换开发测试
        </button>
        <ResultNaming csrf="csrf" onChanged={vi.fn()} />
      </>
    );
  }
  render(
    <OriginProvider>
      <Harness />
    </OriginProvider>,
  );
  await screen.findByText(/共 5 个结果/);
  await userEvent.click(screen.getByRole("button", { name: "补全结果名称" }));
  await userEvent.click(screen.getByRole("button", { name: "切换开发测试" }));
  await screen.findByText(/共 3 个结果/);
  expect(screen.queryByText(/共 5 个结果/)).not.toBeInTheDocument();
  await act(async () => finishOld(Response.json(status(99))));
  expect(screen.queryByText(/共 99 个结果/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "补全结果名称" }));
  expect(api.mock.calls.some(([url]) => url === "/api/result-names/retry?origin=development")).toBe(
    true,
  );
  const oldSignal = api.mock.calls.find(([url]) => url === "/api/result-names/retry")?.[1]?.signal;
  expect(oldSignal?.aborted).toBe(true);
});

it("显示新旧结果命名状态并通过带 CSRF 的入口重试", async () => {
  const changed = vi.fn();
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json({
      total: 5,
      titled: 2,
      pending: String(url).endsWith("/retry") ? 2 : 0,
      fallback: String(url).endsWith("/retry") ? 0 : 2,
      without_prompt: 1,
      available: true,
    }),
  );
  render(<ResultNaming csrf="csrf-token" onChanged={changed} />);
  expect(await screen.findByText(/内容标题 2/)).toBeInTheDocument();
  expect(screen.getByText(/无文字 1/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "补全结果名称" }));
  expect(await screen.findByText(/待处理 2/)).toBeInTheDocument();
  const retry = api.mock.calls.find(([url]) => String(url).endsWith("/retry"));
  expect(retry?.[1]?.method).toBe("POST");
  expect(new Headers(retry?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf-token");
  expect(changed).toHaveBeenCalled();
});

it("未配置时保留功能名，不能触发无效重试；卸载取消状态请求", async () => {
  const api = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({
      total: 1,
      titled: 0,
      pending: 0,
      fallback: 1,
      without_prompt: 0,
      available: false,
    }),
  );
  const view = render(<ResultNaming csrf="csrf" onChanged={vi.fn()} />);
  await screen.findByText(/尚未配置/);
  expect(screen.getByRole("button", { name: "补全结果名称" })).toBeDisabled();
  const signal = api.mock.calls[0]?.[1]?.signal;
  view.unmount();
  expect(signal?.aborted).toBe(true);
});

it("补名请求失败可读且不会伪报已完成", async () => {
  const changed = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).endsWith("/retry")
      ? Response.json({ detail: "配置暂不可用" }, { status: 422 })
      : Response.json({
          total: 1,
          titled: 0,
          pending: 0,
          fallback: 1,
          without_prompt: 0,
          available: true,
        }),
  );
  render(<ResultNaming csrf="csrf" onChanged={changed} />);
  await userEvent.click(await screen.findByRole("button", { name: "补全结果名称" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("配置暂不可用"));
  expect(screen.getByText(/仅功能名 1/)).toBeInTheDocument();
});
