import type { ChatTurn } from "./api";

export function LlmUsageDetails({ turns }: { turns?: Pick<ChatTurn, "llm_usage">[] }) {
  const requests = turns?.flatMap((turn) => turn.llm_usage ?? []) ?? [];
  if (!requests.length) return null;
  const known = requests.filter(
    (usage) => usage.prompt_cache_hit_tokens != null && usage.prompt_cache_miss_tokens != null,
  );
  const hit = known.reduce((sum, usage) => sum + (usage.prompt_cache_hit_tokens ?? 0), 0);
  const miss = known.reduce((sum, usage) => sum + (usage.prompt_cache_miss_tokens ?? 0), 0);
  return (
    <details>
      <summary>模型与用量</summary>
      {requests
        .filter((usage) => usage.model)
        .map((usage, index) => (
          <p key={`${usage.model}-${index}`}>
            实际模型：{usage.model}；{usage.fallback ? "付费回退" : "主模型响应"}；
            {usage.cost_usd == null ? "费用未知" : `费用 $${usage.cost_usd}`}。
          </p>
        ))}
      {known.length ? (
        <p>
          缓存命中：{hit} token；未命中：{miss} token（{known.length} 次请求）。
        </p>
      ) : (
        <p>尚未获得缓存命中统计。</p>
      )}
      {known.length < requests.length && (
        <p>另有 {requests.length - known.length} 次请求未返回完整缓存统计，未计入以上合计。</p>
      )}
      <p className="hint">按模型接口实际返回统计；缓存由供应商管理，不保证每次命中。</p>
    </details>
  );
}
