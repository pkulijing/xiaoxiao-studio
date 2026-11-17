import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MusicComparison } from "./MusicComparison";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("uses complete common inputs and preserves selected model and seed", async () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const onSubmit = vi.fn().mockResolvedValue(undefined);
  const clear = vi.spyOn(window, "clearInterval");
  const sample = {
    id: "case",
    label: "公开测试",
    prompt: "acoustic,hope",
    lyrics: "[Verse]\n原创测试",
    music_seconds: 172,
    source_page: "https://example.com/",
    source_audio: "https://example.com/a.mp3",
    suno_version: "v4.5",
    seeds: [43, 44, 45],
    unknown: ["高级设置"],
    reference_file: { id: "reference" },
    reference_info: { duration: 171.9, codec: "mp3", sample_rate: 48000 },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ available: true, case: sample, jobs: [] }),
    }),
  );
  const view = render(
    <MusicComparison
      models={[{ id: "minimax3", label: "MiniMax Music 3", available: true }]}
      disabled={false}
      onSubmit={onSubmit}
      csrf="test"
    />,
  );
  const button = await screen.findByRole("button", { name: "生成 MiniMax Music 3 · seed 44" });
  fireEvent.click(button);
  await waitFor(() => expect(onSubmit).toHaveBeenCalled());
  expect(onSubmit.mock.calls[0][0]).toMatchObject({
    music_engine: "minimax3",
    comparison_case: "case",
    prompt: sample.prompt,
    lyrics: sample.lyrics,
    seed: 44,
    music_seconds: 172,
  });
  view.unmount();
  expect(clear).toHaveBeenCalled();
  clear.mockRestore();
});

it("评分保存期间禁止修改和重复提交", async () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  let finish: (value: unknown) => void = () => {};
  const pending = new Promise((resolve) => {
    finish = resolve;
  });
  const put = vi.fn(() => pending);
  vi.stubGlobal(
    "fetch",
    vi.fn((_url: string, options?: RequestInit) => {
      if (options?.method === "PUT") return put();
      return Promise.resolve({
        ok: true,
        json: async () => ({
          available: true,
          case: {
            id: "case",
            label: "测试",
            prompt: "test",
            lyrics: "test",
            music_seconds: 30,
            source_page: "https://example.com/",
            source_audio: "https://example.com/a.mp3",
            suno_version: "v4.5",
            seeds: [],
            unknown: [],
            reference_file: { id: "reference" },
            reference_info: { duration: 30, codec: "mp3", sample_rate: 48000 },
          },
          jobs: [
            {
              id: "job",
              status: "completed",
              music_source_id: "source",
              outputs: [{ id: "source", deleted: false }],
              music_rating: { clarity: 1, bass: 1, treble: 1, separation: 1, overall: 1 },
            },
          ],
        }),
      });
    }),
  );
  render(<MusicComparison models={[]} disabled={false} onSubmit={vi.fn()} csrf="test" />);
  const button = await screen.findByRole("button", { name: "保存评分" });
  fireEvent.click(button);
  await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
  expect(button).toBeDisabled();
  for (const select of screen.getAllByRole("combobox")) expect(select).toBeDisabled();
  const form = button.closest("form");
  if (!form) throw new Error("评分表单缺失");
  fireEvent.submit(form);
  expect(put).toHaveBeenCalledTimes(1);
  finish({ ok: true, json: async () => ({}) });
  await waitFor(() => expect(button).not.toBeDisabled());
});

it("旧评分原样回填，旋律留空可保存且补评后刷新保留", async () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const original = { clarity: 2, bass: 5, treble: 3, separation: 4, overall: 5 };
  let stored: Record<string, number> = { ...original };
  const puts: Record<string, number>[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((_url: string, options?: RequestInit) => {
      if (options?.method === "PUT") {
        const body = JSON.parse(String(options.body));
        puts.push(body);
        stored = { ...stored, ...body };
        return Promise.resolve({ ok: true, json: async () => ({ ...stored }) });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({
          available: true,
          case: {
            id: "case",
            label: "测试",
            prompt: "test",
            lyrics: "test",
            music_seconds: 30,
            source_page: "https://example.com/",
            source_audio: "https://example.com/a.mp3",
            suno_version: "v4.5",
            seeds: [],
            unknown: [],
            reference_file: { id: "reference" },
            reference_info: { duration: 30, codec: "mp3", sample_rate: 48000 },
          },
          jobs: [
            {
              id: "job",
              status: "completed",
              music_source_id: "source",
              outputs: [{ id: "source", deleted: false }],
              music_rating: { ...stored },
            },
          ],
        }),
      });
    }),
  );
  const props = { models: [], disabled: false, onSubmit: vi.fn(), csrf: "test" };
  const view = render(<MusicComparison {...props} />);
  const melody = await screen.findByRole("combobox", { name: "旋律喜爱度（可选）" });
  expect(melody).toHaveValue("");
  expect(melody).not.toBeRequired();
  expect(screen.getByLabelText("低频表现")).toHaveValue("5");
  fireEvent.click(screen.getByRole("button", { name: "保存评分" }));
  await waitFor(() => expect(puts).toEqual([original]));
  await screen.findByText("评分已保存");
  fireEvent.change(melody, { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "保存评分" }));
  await waitFor(() => expect(puts[1]).toEqual({ ...original, melody: 4 }));
  await screen.findByText("评分已保存");
  view.unmount();
  render(<MusicComparison {...props} />);
  expect(await screen.findByRole("combobox", { name: "旋律喜爱度（可选）" })).toHaveValue("4");
  expect(screen.getByLabelText("低频表现")).toHaveValue("5");
  expect(screen.getByLabelText("总体偏好")).toHaveValue("5");
});
