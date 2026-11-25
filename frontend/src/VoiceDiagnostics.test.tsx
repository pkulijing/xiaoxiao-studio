import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { request } from "./api";
import { VoiceDiagnostics } from "./VoiceDiagnostics";

vi.mock("./api", () => ({ request: vi.fn() }));
afterEach(() => vi.resetAllMocks());
const turns = [{ id: "turn-1" }];
const response = {
  retention_days: 30,
  turns: [
    {
      turn_id: "turn-1",
      requests: [
        {
          request_id: "req-1",
          status: "complete",
          events: [
            {
              kind: "chunk",
              chunk: {
                choices: [
                  {
                    delta: {
                      tool_calls: [
                        { index: 0, function: { name: "edit_character_image", arguments: "{}" } },
                      ],
                    },
                    finish_reason: "tool_calls",
                  },
                ],
              },
            },
            {
              kind: "tool_result",
              call_id: "call-1",
              receipt: { status: "accepted", task_id: "image-1" },
            },
            { kind: "end", status: "completed" },
          ],
        },
      ],
    },
  ],
};

it("按需读取、显示工具与受理证据，并提供详情和下载", async () => {
  vi.mocked(request).mockResolvedValue(response);
  const { rerender } = render(<VoiceDiagnostics jobId="job-1" turns={turns} />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  expect(await screen.findByText(/1 次请求/)).toBeInTheDocument();
  expect(screen.getByText(/返回了工具调用/)).toBeInTheDocument();
  expect(screen.getByText(/finish_reason：tool_calls/)).toBeInTheDocument();
  expect(screen.getByText(/工具受理结果：.*accepted/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "下载诊断 JSON" })).toHaveAttribute(
    "href",
    "/api/voice-calls/job-1/diagnostics?download=true",
  );
  rerender(<VoiceDiagnostics jobId="job-1" turns={[...turns, { id: "turn-2" }]} />);
  expect(request).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/第 2 轮.*未采集/)).toBeInTheDocument();
});

it("旧记录和采集失败明确展示", async () => {
  vi.mocked(request).mockResolvedValue({ turns: [], retention_days: 30 });
  render(<VoiceDiagnostics jobId="old" turns={[{ id: "t", llm_diagnostic_error: "写入失败" }]} />);
  expect(screen.getByText(/诊断采集失败：写入失败/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  expect(await screen.findByText(/第 1 轮.*未采集/)).toBeInTheDocument();
});

it("关闭、切换通话、卸载取消读取，迟到响应不会串入新通话", async () => {
  let resolveFirst: (value: unknown) => void = () => {};
  vi.mocked(request).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        resolveFirst = resolve;
      }),
  );
  const { rerender, unmount } = render(<VoiceDiagnostics jobId="first" turns={turns} />);
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  await waitFor(() => expect(request).toHaveBeenCalledOnce());
  const signal = vi.mocked(request).mock.calls[0][2]?.signal;
  rerender(<VoiceDiagnostics jobId="second" turns={turns} />);
  expect(signal?.aborted).toBe(true);
  resolveFirst(response);
  await waitFor(() => expect(screen.queryByText(/1 次请求/)).not.toBeInTheDocument());
  vi.mocked(request).mockImplementation(() => new Promise(() => {}));
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  const secondSignal = vi.mocked(request).mock.calls[1][2]?.signal;
  fireEvent.click(screen.getByRole("button", { name: "收起调用诊断" }));
  expect(secondSignal?.aborted).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  await waitFor(() => expect(request).toHaveBeenCalledTimes(3));
  const thirdSignal = vi.mocked(request).mock.calls[2][2]?.signal;
  unmount();
  expect(thirdSignal?.aborted).toBe(true);
});

it("展示清理与截断，未返回工具不推断拒绝原因", async () => {
  vi.mocked(request).mockResolvedValue({
    retention_days: 30,
    turns: [
      {
        turn_id: "turn-1",
        requests: [
          { request_id: "r", status: "truncated", truncated: true, cleaned: true, events: [] },
        ],
      },
    ],
  });
  render(<VoiceDiagnostics jobId="job" turns={turns} />);
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  expect(await screen.findByText(/已清理/)).toBeInTheDocument();
  expect(screen.getByText(/响应记录已截断/)).toBeInTheDocument();
  expect(screen.getByText(/现存记录未见工具调用/)).toBeInTheDocument();
  expect(screen.queryByText(/内容拦截/)).not.toBeInTheDocument();
});

it("删除对话后移除入口并取消在途读取", async () => {
  vi.mocked(request).mockImplementation(() => new Promise(() => {}));
  const { rerender } = render(<VoiceDiagnostics jobId="job" turns={turns} />);
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  await waitFor(() => expect(request).toHaveBeenCalledOnce());
  const signal = vi.mocked(request).mock.calls[0][2]?.signal;
  rerender(<VoiceDiagnostics jobId="job" turns={turns} unavailable />);
  expect(signal?.aborted).toBe(true);
  expect(screen.queryByRole("button", { name: "调用诊断" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "下载诊断 JSON" })).not.toBeInTheDocument();
});

it("读取失败可显式刷新重试", async () => {
  vi.mocked(request)
    .mockRejectedValueOnce(new Error("服务暂不可用"))
    .mockResolvedValueOnce(response);
  render(<VoiceDiagnostics jobId="job" turns={turns} />);
  fireEvent.click(screen.getByRole("button", { name: "调用诊断" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("服务暂不可用");
  fireEvent.click(screen.getByRole("button", { name: "刷新诊断" }));
  expect(await screen.findByText(/1 次请求/)).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
