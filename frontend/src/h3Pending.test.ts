import { beforeEach, expect, it } from "vitest";
import { readPendingSubmission } from "./storage";

beforeEach(() => localStorage.clear());
const legacy = {
  id: "legacy",
  payload: {
    id: "legacy",
    workflow: "h3_image",
    prompt: "caption",
    aspect: "square",
    seed: 43,
    target_id: null,
    reference_id: null,
    fast: false,
  },
};
it("旧H3待确认请求保留原先实际开启的扩写", () => {
  localStorage.setItem("studio-pending", JSON.stringify(legacy));
  expect(readPendingSubmission()?.payload.enhance).toBe(true);
});
it("明确关闭的扩写不会被恢复覆盖", () => {
  localStorage.setItem(
    "studio-pending",
    JSON.stringify({ ...legacy, payload: { ...legacy.payload, enhance: false } }),
  );
  expect(readPendingSubmission()?.payload.enhance).toBe(false);
});
it("其他模型的待确认请求保持原参数", () => {
  const other = { ...legacy, payload: { ...legacy.payload, workflow: "moss" } };
  localStorage.setItem("studio-pending", JSON.stringify(other));
  expect(readPendingSubmission()).toEqual(other);
});
