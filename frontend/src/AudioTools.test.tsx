import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AudioTools } from "./AudioTools";

beforeEach(() => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
const wav = new File(["wav"], "first.wav", { type: "audio/wav" });
const mp3 = new File(["mp3"], "second.mp3", { type: "audio/mpeg" });
const output = { id: "result", name: "result.mp3", media_type: "audio/mpeg" };
it("WAV转换后可试听和下载，提交csrf", async () => {
  const api = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(output));
  render(<AudioTools csrf="csrf" />);
  await userEvent.upload(screen.getByLabelText("选择 WAV 文件"), wav);
  await userEvent.click(screen.getByRole("button", { name: "转换为 MP3" }));
  expect(await screen.findByLabelText("音频工具结果")).toHaveAttribute("src", "/api/files/result");
  expect(screen.getByRole("link", { name: /下载 result.mp3/ })).toHaveAttribute(
    "href",
    "/api/files/result?download=true",
  );
  const [url, options] = api.mock.calls[0];
  expect(url).toBe("/api/audio/tools/convert");
  expect((options?.body as FormData).get("file")).toBe(wav);
  expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe("csrf");
});
it("混合合并按调整后的顺序提交，可选择WAV并移除文件", async () => {
  const api = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(output));
  render(<AudioTools csrf="csrf" />);
  await userEvent.click(screen.getByRole("button", { name: "MP3 / WAV 合并" }));
  await userEvent.upload(screen.getByLabelText("添加 MP3 / WAV 文件"), [wav, mp3]);
  await userEvent.click(screen.getByRole("button", { name: "上移 second.mp3" }));
  await userEvent.selectOptions(screen.getByLabelText("合并输出格式"), "wav");
  await userEvent.click(screen.getByRole("button", { name: "按顺序合并" }));
  await screen.findByLabelText("音频工具结果");
  const body = api.mock.calls[0][1]?.body as FormData;
  expect(body.getAll("files")).toEqual([mp3, wav]);
  expect(body.get("output_format")).toBe("wav");
  await userEvent.click(screen.getByRole("button", { name: "移除 first.wav" }));
  expect(screen.getByRole("button", { name: "按顺序合并" })).toBeDisabled();
});
it("卸载会取消请求，迟到的结果不会更新组件", async () => {
  let finish: ((value: Response) => void) | undefined;
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const { unmount } = render(<AudioTools csrf="csrf" />);
  await userEvent.upload(screen.getByLabelText("选择 WAV 文件"), wav);
  await userEvent.click(screen.getByRole("button", { name: "转换为 MP3" }));
  const signal = api.mock.calls[0][1]?.signal;
  unmount();
  expect(signal?.aborted).toBe(true);
  finish?.(Response.json(output));
  await waitFor(() => expect(screen.queryByLabelText("音频工具结果")).not.toBeInTheDocument());
});

it("取消后允许再次提交，旧请求迟到也不会覆盖新结果", async () => {
  const responses: ((value: Response) => void)[] = [];
  const api = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(() => new Promise((resolve) => responses.push(resolve)));
  const { unmount } = render(<AudioTools csrf="csrf" />);
  await userEvent.upload(screen.getByLabelText("选择 WAV 文件"), wav);
  await userEvent.click(screen.getByRole("button", { name: "转换为 MP3" }));
  await userEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(api.mock.calls[0][1]?.signal?.aborted).toBe(true);
  await userEvent.click(screen.getByRole("button", { name: "转换为 MP3" }));
  responses[1](Response.json(output));
  await screen.findByLabelText("音频工具结果");
  responses[0](Response.json({ ...output, id: "old-result" }));
  await waitFor(() =>
    expect(screen.getByLabelText("音频工具结果")).toHaveAttribute("src", "/api/files/result"),
  );
  unmount();
  render(<AudioTools csrf="csrf" />);
  expect(screen.queryByLabelText("音频工具结果")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "转换为 MP3" })).toBeDisabled();
});

it("拒绝不支持的文件和超过合并数量上限的输入", async () => {
  const user = userEvent.setup({ applyAccept: false });
  const api = vi.spyOn(globalThis, "fetch");
  render(<AudioTools csrf="csrf" />);
  await user.upload(screen.getByLabelText("选择 WAV 文件"), mp3);
  expect(screen.getByRole("alert")).toHaveTextContent("请选择 WAV 文件");
  await user.click(screen.getByRole("button", { name: "MP3 / WAV 合并" }));
  await user.upload(
    screen.getByLabelText("添加 MP3 / WAV 文件"),
    Array.from(
      { length: 21 },
      (_, index) => new File(["x"], `${index}.wav`, { type: "audio/wav" }),
    ),
  );
  expect(screen.getByRole("alert")).toHaveTextContent("最多 20 个文件");
  expect(screen.getByRole("button", { name: "按顺序合并" })).toBeDisabled();
  expect(api).not.toHaveBeenCalled();
});
