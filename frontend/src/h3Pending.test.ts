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
it("旧H3待确认请求不再补充扩写开关", () => {
  localStorage.setItem("studio-pending", JSON.stringify(legacy));
  expect(readPendingSubmission()).toEqual(legacy);
});
it.each([true, false])("移除旧请求中的扩写开关 %s", (enhance) => {
  localStorage.setItem(
    "studio-pending",
    JSON.stringify({ ...legacy, payload: { ...legacy.payload, enhance } }),
  );
  expect(readPendingSubmission()).toEqual(legacy);
});
it("其他模型的待确认请求保持原参数", () => {
  const other = { ...legacy, payload: { ...legacy.payload, workflow: "moss" } };
  localStorage.setItem("studio-pending", JSON.stringify(other));
  expect(readPendingSubmission()).toEqual(other);
});
