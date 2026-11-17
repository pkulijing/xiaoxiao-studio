import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { LlmUsageDetails } from "./LlmUsage";

it("展示对话实际模型和付费回退，费用缺失明确标为未知", () => {
  render(
    <LlmUsageDetails
      turns={[
        {
          llm_usage: [
            {
              prompt_tokens: null,
              prompt_cache_hit_tokens: null,
              prompt_cache_miss_tokens: null,
              model: "deepseek/fixture",
              fallback: true,
              cost_usd: null,
            },
          ],
        },
      ]}
    />,
  );
  expect(screen.getByText(/deepseek\/fixture/)).toBeInTheDocument();
  expect(screen.getByText(/付费回退/)).toBeInTheDocument();
  expect(screen.getByText(/费用未知/)).toBeInTheDocument();
});

it("汇总图片工具两次请求，缺失统计不当成零miss", () => {
  render(
    <LlmUsageDetails
      turns={[
        {
          llm_usage: [
            { prompt_tokens: 100, prompt_cache_hit_tokens: 80, prompt_cache_miss_tokens: 20 },
            { prompt_tokens: 140, prompt_cache_hit_tokens: 100, prompt_cache_miss_tokens: 40 },
            { prompt_tokens: null, prompt_cache_hit_tokens: null, prompt_cache_miss_tokens: null },
          ],
        },
      ]}
    />,
  );
  expect(screen.getByText(/缓存命中：180 token/)).toBeInTheDocument();
  expect(screen.getByText(/未命中：60 token/)).toBeInTheDocument();
  expect(screen.getByText(/另有 1 次请求未返回完整缓存统计/)).toBeInTheDocument();
});

it("只有缺失usage时明确表示未知", () => {
  render(
    <LlmUsageDetails
      turns={[
        {
          llm_usage: [
            { prompt_tokens: 90, prompt_cache_hit_tokens: null, prompt_cache_miss_tokens: null },
          ],
        },
      ]}
    />,
  );
  expect(screen.getByText(/尚未获得缓存命中统计/)).toBeInTheDocument();
  expect(screen.queryByText(/未命中：0/)).not.toBeInTheDocument();
});
