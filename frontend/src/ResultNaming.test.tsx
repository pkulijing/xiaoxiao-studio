import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ResultNaming } from "./ResultNaming";

afterEach(() => vi.restoreAllMocks());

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
