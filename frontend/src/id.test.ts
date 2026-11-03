import { expect, it, vi } from "vitest";
import { createJobId } from "./id";

it("普通 HTTP 手机页面仍生成 UUID，不依赖安全上下文 randomUUID", () => {
  vi.spyOn(crypto, "getRandomValues").mockImplementation((array) => {
    (array as Uint8Array).fill(1);
    return array;
  });
  expect(createJobId()).toBe("01010101-0101-4101-8101-010101010101");
  vi.restoreAllMocks();
});
