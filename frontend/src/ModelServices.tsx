import { useEffect, useRef, useState } from "react";
import { request, submissionOrigin } from "./api";
import "./model-services.css";

type Settings = {
  provider: "openrouter" | "legacy";
  model: string;
  policy: "free_first" | "free_only" | "legacy";
  fallback: string | null;
  key_configured: boolean;
  legacy_available: boolean;
  vision: boolean | null;
  paid_model: string;
  vision_model: string;
  language_model: string | null;
  language_effective_model: string;
};
type CapabilityGroup = "language" | "vision";
type Model = {
  id: string;
  name?: string | null;
  description?: string | null;
  free_candidate: boolean;
  free_reasons?: string[];
  stealth_status: string;
  stealth_evidence?: string[];
  pricing?: Record<string, unknown>;
  context_length?: number | null;
  architecture?: { input_modalities?: string[]; output_modalities?: string[] };
  supported_parameters?: string[];
  created?: number | null;
  first_seen?: string | null;
  last_seen?: string | null;
  capability_group: CapabilityGroup | null;
};
type Catalogue = {
  reports?: Model[];
  free_candidates: Model[];
  stealth_candidates: Model[];
  free_groups: Record<CapabilityGroup, Model[]>;
  stealth_groups: Record<CapabilityGroup, Model[]>;
  events: { kind?: string; type?: string; model_id: string; before?: unknown; after?: unknown }[];
  counts: { total: number; free: number; stealth: number };
  checked_at: string | null;
  error: string | null;
  refreshing: boolean;
  stale: boolean;
};
type Usage = {
  model?: string | null;
  requested_model?: string | null;
  provider?: string | null;
  cost_usd?: number | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  elapsed_seconds?: number | null;
  fallback?: boolean | null;
};
type Trial = {
  id: string;
  origin: string;
  prompt: string;
  text: string;
  status: string;
  error: string | null;
  created_at: string;
  usage: Usage | null;
  route?: CapabilityGroup;
};
type Snapshot = { settings: Settings; catalogue: Catalogue; trials: Trial[] };
type Draft = {
  provider: Settings["provider"];
  policy: "free_first" | "free_only";
  vision_model: string;
  language_model: string;
};
const FREE = "openrouter/free";
const eventNames: Record<string, string> = {
  added: "新上架",
  removed: "已下架",
  reappeared: "重新上架",
  price_changed: "价格变化",
  free_status_changed: "免费状态变化",
  metadata_changed: "信息变化",
};
function date(value?: string | number | null) {
  if (!value) return "未知";
  const parsed = new Date(typeof value === "number" ? value * 1000 : value);
  return Number.isNaN(parsed.getTime()) ? "未知" : parsed.toLocaleString("zh-CN");
}
function price(value: unknown) {
  if (
    (typeof value !== "string" && typeof value !== "number") ||
    value === "" ||
    !Number.isFinite(Number(value))
  )
    return "未知";
  return `$${(Number(value) * 1_000_000).toLocaleString("en-US", { maximumFractionDigits: 6 })} / 百万 token`;
}

export function ModelServices({ csrf }: { csrf: string | null }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [draft, setDraft] = useState<Draft>({
    provider: "openrouter",
    policy: "free_first",
    vision_model: FREE,
    language_model: "",
  });
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const [checking, setChecking] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [trying, setTrying] = useState(false);
  const [freeOnly, setFreeOnly] = useState(true);
  const [stealthOnly, setStealthOnly] = useState(false);
  const [search, setSearch] = useState("");
  const [prompt, setPrompt] = useState("");
  const [trialModel, setTrialModel] = useState("");
  const [trialRoute, setTrialRoute] = useState<CapabilityGroup>("language");
  const [group, setGroup] = useState<CapabilityGroup>("vision");
  const [loadVersion, setLoadVersion] = useState(0);
  const controllers = useRef(new Set<AbortController>());
  const alive = useRef(false);
  const edited = useRef(0);
  const keyEdited = useRef(0);
  const origin = submissionOrigin();
  const catalogue = snapshot?.catalogue;

  useEffect(() => {
    alive.current = true;
    if (loadVersion > 0) setError("");
    const controller = new AbortController();
    controllers.current.add(controller);
    void request<Snapshot>(`/model-services?origin=${origin}`, null, { signal: controller.signal })
      .then((value) => {
        if (controller.signal.aborted) return;
        setSnapshot(value);
        if (!edited.current)
          setDraft({
            provider:
              value.settings.provider === "legacy" && !value.settings.key_configured
                ? "openrouter"
                : value.settings.provider,
            vision_model: value.settings.vision_model || FREE,
            language_model: value.settings.language_model || "",
            policy: value.settings.policy === "free_only" ? "free_only" : "free_first",
          });
        setError("");
      })
      .catch((failure) => {
        if (!controller.signal.aborted)
          setError(failure instanceof Error ? failure.message : "读取模型服务失败");
      });
    const pending = controllers.current;
    return () => {
      alive.current = false;
      for (const item of pending) item.abort();
      pending.clear();
    };
  }, [origin, loadVersion]);

  useEffect(() => {
    if (!catalogue?.refreshing) return;
    const controller = new AbortController();
    controllers.current.add(controller);
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const value = await request<Snapshot>(`/model-services?origin=${origin}`, null, {
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        // 轮询仅更新目录，避免覆盖刚保存的配置或刚返回的试用。
        setSnapshot((old) => (old ? { ...old, catalogue: value.catalogue } : old));
        if (value.catalogue.refreshing) timer = setTimeout(poll, 1200);
      } catch (failure) {
        if (!controller.signal.aborted) {
          setError(failure instanceof Error ? failure.message : "刷新状态读取失败");
          timer = setTimeout(poll, 3000);
        }
      }
    };
    timer = setTimeout(poll, 1200);
    return () => {
      controller.abort();
      controllers.current.delete(controller);
      clearTimeout(timer);
    };
  }, [catalogue?.refreshing, origin]);

  function edit(values: Partial<Draft>) {
    edited.current += 1;
    setDraft((old) => ({ ...old, ...values }));
  }
  async function post<T>(path: string, body?: unknown) {
    const controller = new AbortController();
    controllers.current.add(controller);
    try {
      const result = await request<T>(`/model-services/${path}`, csrf, {
        method: "POST",
        signal: controller.signal,
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
      if (controller.signal.aborted) throw new DOMException("已取消", "AbortError");
      return result;
    } finally {
      controllers.current.delete(controller);
    }
  }
  function failure(value: unknown) {
    if (alive.current && !(value instanceof DOMException && value.name === "AbortError"))
      setError(value instanceof Error ? value.message : "操作失败");
  }
  async function save() {
    if (saving) return;
    setSaving(true);
    setError("");
    setNotice("");
    const revision = edited.current;
    const keyRevision = keyEdited.current;
    try {
      const value = await post<{ settings: Settings }>("settings", { ...draft, api_key: key });
      if (!alive.current) return;
      setSnapshot((old) => (old ? { ...old, settings: value.settings } : old));
      if (keyRevision === keyEdited.current) setKey("");
      if (revision === edited.current)
        setDraft((old) => ({
          ...old,
          provider: value.settings.provider,
          vision_model: value.settings.vision_model || old.vision_model,
          language_model: value.settings.language_model || "",
          policy: value.settings.policy === "free_only" ? "free_only" : "free_first",
        }));
      setNotice("已保存，新请求将使用当前设置。");
    } catch (value) {
      failure(value);
    } finally {
      if (alive.current) setSaving(false);
    }
  }
  async function check() {
    setChecking(true);
    setError("");
    setNotice("");
    try {
      const value = await post<{ available: boolean; error: string | null }>("check");
      if (alive.current) {
        if (value.available) setNotice("连接检查通过");
        else setError(value.error || "连接检查失败");
      }
    } catch (value) {
      failure(value);
    } finally {
      if (alive.current) setChecking(false);
    }
  }
  async function refresh() {
    setRefreshing(true);
    setError("");
    try {
      const value = await post<{ catalogue: Catalogue }>("refresh");
      if (alive.current) setSnapshot((old) => (old ? { ...old, catalogue: value.catalogue } : old));
    } catch (value) {
      failure(value);
    } finally {
      if (alive.current) setRefreshing(false);
    }
  }
  async function tryModel() {
    if (trying) return;
    setTrying(true);
    setError("");
    try {
      const value = await post<Trial>("try", {
        prompt,
        route: trialRoute,
        ...(trialModel ? { model: trialModel } : {}),
      });
      if (alive.current)
        setSnapshot((old) =>
          old
            ? {
                ...old,
                trials: [value, ...old.trials.filter((trial) => trial.id !== value.id)].slice(
                  0,
                  20,
                ),
              }
            : old,
        );
    } catch (value) {
      failure(value);
    } finally {
      if (alive.current) setTrying(false);
    }
  }

  const settings = snapshot?.settings;
  const candidates = catalogue?.free_candidates.filter((model) => model.capability_group) ?? [];
  const reports = catalogue?.reports ?? [
    ...new Map(
      [...(catalogue?.free_candidates ?? []), ...(catalogue?.stealth_candidates ?? [])].map(
        (model) => [model.id, model],
      ),
    ).values(),
  ];
  const models = reports.filter(
    (model) =>
      model.capability_group === group &&
      (!freeOnly || model.free_candidate) &&
      (!stealthOnly || model.stealth_status === "candidate") &&
      `${model.id} ${model.name ?? ""}`.toLowerCase().includes(search.toLowerCase()),
  );
  const unsaved =
    settings &&
    (draft.provider !== settings.provider ||
      (draft.provider === "openrouter" &&
        (draft.vision_model !== settings.vision_model ||
          draft.language_model !== (settings.language_model || "") ||
          draft.policy !== settings.policy)) ||
      key.length > 0);
  const configured =
    settings?.provider === "legacy" ? settings.legacy_available : settings?.key_configured;
  const options = [...new Map(candidates.map((model) => [model.id, model])).values()].filter(
    (model) => model.id !== FREE,
  );
  const visionOptions = options.filter((model) => model.capability_group === "vision");
  const languageOptions = options.filter((model) => model.capability_group === "language");
  const trialOptions = trialRoute === "vision" ? visionOptions : languageOptions;

  return (
    <div className="model-services">
      <section className="panel">
        <span className="eyebrow">MODEL SERVICES</span>
        <h2>模型服务</h2>
        <p>统一管理聊天、语音、Prompt 优化与结果命名使用的模型。切换应用于新请求。</p>
        {!snapshot && !error && <output>正在读取模型服务…</output>}
        {error && <p role="alert">{error}</p>}
        {notice && <output>{notice}</output>}
        {!snapshot && error && (
          <button type="button" onClick={() => setLoadVersion((old) => old + 1)}>
            重新读取
          </button>
        )}
        {settings && (
          <section className="model-current" aria-label="已保存的模型设置">
            <strong>
              当前生效：{settings.provider === "openrouter" ? "OpenRouter" : "原 LLM 服务"}
            </strong>
            {settings.provider === "openrouter" ? (
              <>
                <span>
                  视觉与带图 Prompt 优化：<code>{settings.vision_model}</code>
                </span>
                <span>
                  文字请求：<code>{settings.language_effective_model}</code>
                </span>
                {!settings.language_model && (
                  <small>纯语言未独立配置，文字请求沿用视觉模型。</small>
                )}
              </>
            ) : (
              <code>{settings.model || "未配置模型"}</code>
            )}
            <span>{settings.key_configured ? "Key 已配置" : "OpenRouter Key 尚未配置"}</span>
            <span>
              {settings.provider === "legacy"
                ? "手动使用原 LLM 配置"
                : settings.fallback
                  ? `免费优先，失败回退付费 ${settings.fallback}`
                  : settings.policy === "free_only"
                    ? "仅免费，不回退付费模型"
                    : "按当前主模型调用，无付费回退"}
            </span>
            {!configured && (
              <p role="alert">
                当前渠道尚不可用，请填写 Key 后保存，或明确选择已配置的原 LLM 服务。
              </p>
            )}
          </section>
        )}
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <label htmlFor="model-provider">默认渠道</label>
          <select
            id="model-provider"
            value={draft.provider}
            onChange={(event) => edit({ provider: event.target.value as Draft["provider"] })}
          >
            <option value="openrouter">OpenRouter</option>
            <option value="legacy" disabled={!settings?.legacy_available}>
              原 LLM 服务{!settings?.legacy_available ? "（未配置）" : ""}
            </option>
          </select>
          <label htmlFor="openrouter-key">OpenRouter API Key</label>
          <input
            id="openrouter-key"
            type="password"
            autoComplete="new-password"
            autoCapitalize="none"
            spellCheck={false}
            value={key}
            maxLength={1024}
            placeholder="输入新 Key；留空保留已保存的 Key"
            onChange={(event) => {
              keyEdited.current += 1;
              setKey(event.target.value);
            }}
          />
          <small>
            仅在保存时发送；留空保留原 Key。可在{" "}
            <a href="https://openrouter.ai/settings/keys" target="_blank" rel="noreferrer">
              OpenRouter 创建 Key
            </a>
            ，然后回到本页填写。
          </small>
          <label htmlFor="model-policy">回退策略</label>
          <select
            id="model-policy"
            disabled={draft.provider !== "openrouter"}
            value={draft.policy}
            onChange={(event) => edit({ policy: event.target.value as Draft["policy"] })}
          >
            <option value="free_first">免费优先，失败回退付费 DeepSeek</option>
            <option value="free_only">仅免费，失败时直接报错</option>
          </select>
          <label htmlFor="openrouter-vision-model">视觉多模态模型（必选）</label>
          <select
            id="openrouter-vision-model"
            required
            disabled={draft.provider !== "openrouter"}
            value={draft.vision_model}
            onChange={(event) => edit({ vision_model: event.target.value })}
          >
            <option value={FREE}>免费自动路由（openrouter/free）</option>
            {draft.vision_model !== FREE &&
              !visionOptions.some((model) => model.id === draft.vision_model) && (
                <option value={draft.vision_model}>{draft.vision_model}（已保存选择）</option>
              )}
            {visionOptions.map((model) => (
              <option key={model.id} value={model.id}>
                {model.name || model.id}
              </option>
            ))}
          </select>
          <small>用于带参考图的 Prompt 优化；免费自动路由会按请求的图像能力筛选。</small>
          <label htmlFor="openrouter-language-model">纯语言模型（可选）</label>
          <select
            id="openrouter-language-model"
            disabled={draft.provider !== "openrouter"}
            value={draft.language_model}
            onChange={(event) => edit({ language_model: event.target.value })}
          >
            <option value="">沿用视觉模型</option>
            {draft.language_model &&
              !languageOptions.some((model) => model.id === draft.language_model) && (
                <option value={draft.language_model}>{draft.language_model}（已保存选择）</option>
              )}
            {languageOptions.map((model) => (
              <option key={model.id} value={model.id}>
                {model.name || model.id}
              </option>
            ))}
          </select>
          <small>用于聊天、语音、口播、结果命名及不带图片的 Prompt 优化。留空沿用视觉模型。</small>
          {draft.provider === "openrouter" && draft.policy === "free_first" && (
            <small>
              免费请求失败时可能产生 DeepSeek 费用。当前回退：{settings?.paid_model || "DeepSeek"}。
            </small>
          )}
          {unsaved && <p className="model-pending">选择尚未保存，点击「保存并应用」生效。</p>}
          <div className="model-toolbar">
            <button className="primary" type="submit" disabled={!snapshot || saving}>
              {saving ? "保存中…" : "保存并应用"}
            </button>
            <button
              type="button"
              disabled={!settings?.key_configured || checking || saving}
              onClick={() => void check()}
            >
              {checking ? "检查中…" : "检查已保存的连接"}
            </button>
          </div>
        </form>
      </section>

      <section className="panel">
        <h2>免费与匿名模型</h2>
        <p>服务运行时每六小时检查。匿名候选来自名称和说明的线索，身份与质量尚未验证。</p>
        {catalogue && (
          <>
            <div className="model-toolbar">
              <span>
                目录 {catalogue.counts.total} · 免费 {catalogue.counts.free} · 匿名{" "}
                {catalogue.counts.stealth}
              </span>
              <button
                type="button"
                disabled={refreshing || catalogue.refreshing}
                onClick={() => void refresh()}
              >
                {refreshing || catalogue.refreshing ? "正在刷新…" : "刷新模型目录"}
              </button>
            </div>
            <p className="model-muted">
              可选免费聊天模型：视觉多模态 {catalogue.free_groups?.vision.length ?? 0} · 纯语言{" "}
              {catalogue.free_groups?.language.length ?? 0}。生成类与未知模态不列入这两类。
            </p>
            <p className="model-muted">
              最近成功：{date(catalogue.checked_at)}
              {catalogue.stale ? " · 缓存已过期，保留上次成功结果" : ""}
            </p>
            {catalogue.error && <p role="alert">{catalogue.error}</p>}
            <label htmlFor="model-capability-group">模型类别</label>
            <select
              id="model-capability-group"
              value={group}
              onChange={(event) => setGroup(event.target.value as CapabilityGroup)}
            >
              <option value="vision">视觉多模态</option>
              <option value="language">纯语言</option>
            </select>
            <div className="model-toolbar model-filters">
              <label>
                <input
                  type="checkbox"
                  checked={freeOnly}
                  onChange={(event) => setFreeOnly(event.target.checked)}
                />
                仅免费候选
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={stealthOnly}
                  onChange={(event) => setStealthOnly(event.target.checked)}
                />
                仅匿名候选
              </label>
            </div>
            <label htmlFor="model-search">搜索模型</label>
            <input
              id="model-search"
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="名称或模型 ID"
            />
            <div className="model-candidates">
              {!models.length && (
                <p>
                  {catalogue.checked_at
                    ? "没有符合筛选条件的候选。"
                    : "尚无成功目录，请刷新模型目录。"}
                </p>
              )}
              {models.slice(0, 50).map((model) => (
                <article key={model.id} className="model-card">
                  <h3>
                    <a
                      href={`https://openrouter.ai/${model.id.split("/").map(encodeURIComponent).join("/")}`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {model.name || model.id}
                    </a>
                  </h3>
                  <code>{model.id}</code>
                  <p>
                    {model.free_candidate ? "免费候选" : "含付费项或价格待确认"}
                    {model.stealth_status === "candidate"
                      ? " · 匿名候选"
                      : model.stealth_status === "ended"
                        ? " · 匿名试用已结束"
                        : ""}
                  </p>
                  <dl>
                    <div>
                      <dt>上下文</dt>
                      <dd>{model.context_length?.toLocaleString() ?? "未知"}</dd>
                    </div>
                    <div>
                      <dt>输入 / 输出</dt>
                      <dd>
                        {model.architecture?.input_modalities?.join(", ") || "未知"} /{" "}
                        {model.architecture?.output_modalities?.join(", ") || "未知"}
                      </dd>
                    </div>
                    <div>
                      <dt>输入价格</dt>
                      <dd>{price(model.pricing?.prompt)}</dd>
                    </div>
                    <div>
                      <dt>输出价格</dt>
                      <dd>{price(model.pricing?.completion)}</dd>
                    </div>
                    <div>
                      <dt>发布</dt>
                      <dd>{date(model.created)}</dd>
                    </div>
                    <div>
                      <dt>首次发现</dt>
                      <dd>{date(model.first_seen)}</dd>
                    </div>
                  </dl>
                  <details>
                    <summary>能力、报价与匿名证据</summary>
                    <p>{model.description || "暂无说明"}</p>
                    <p>能力：{model.supported_parameters?.join(", ") || "未知"}</p>
                    <pre>{JSON.stringify(model.pricing ?? {}, null, 2)}</pre>
                    {model.stealth_evidence?.map((evidence, index) => (
                      <p key={`${index}-${evidence}`}>{evidence}</p>
                    ))}
                    {model.free_reasons?.map((reason) => (
                      <p key={reason}>{reason}</p>
                    ))}
                  </details>
                  {model.free_candidate && model.capability_group && (
                    <div className="model-toolbar">
                      <button
                        type="button"
                        onClick={() => {
                          edit({
                            provider: "openrouter",
                            ...(model.capability_group === "vision"
                              ? { vision_model: model.id }
                              : { language_model: model.id }),
                          });
                          setNotice("已选择候选，请保存后应用。");
                        }}
                      >
                        {model.capability_group === "vision" ? "选作视觉模型" : "选作纯语言模型"}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setTrialModel(model.id);
                          setTrialRoute(model.capability_group as CapabilityGroup);
                          document.getElementById("model-trial-prompt")?.focus();
                        }}
                      >
                        选择试用
                      </button>
                    </div>
                  )}
                </article>
              ))}
            </div>
            {models.length > 50 && <p>仅显示前 50 项，请搜索缩小范围。</p>}
            <details>
              <summary>最近一次目录变化（{catalogue.events.length}）</summary>
              {catalogue.events.length ? (
                catalogue.events.slice(0, 100).map((event, index) => (
                  <details key={`${event.model_id}-${index}`} className="model-change">
                    <summary>
                      {eventNames[event.kind || event.type || ""] || event.kind || event.type} ·{" "}
                      {event.model_id}
                    </summary>
                    <p>变化前</p>
                    <pre>{JSON.stringify(event.before ?? null, null, 2)}</pre>
                    <p>变化后</p>
                    <pre>{JSON.stringify(event.after ?? null, null, 2)}</pre>
                  </details>
                ))
              ) : (
                <p>没有新变化；首次检查建立基线。</p>
              )}
            </details>
          </>
        )}
      </section>

      <section className="panel">
        <h2>模型试用</h2>
        <p>使用已保存的 Key 与回退策略。试用独立保存，不加入作品历史。</p>
        <p className="model-muted">
          此处仅发送文本，可测试两类配置的文字回复；看图能力请在带参考图的 Prompt 优化中验证。
        </p>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void tryModel();
          }}
        >
          <label htmlFor="model-trial-route">试用配置</label>
          <select
            id="model-trial-route"
            value={trialRoute}
            onChange={(event) => {
              setTrialRoute(event.target.value as CapabilityGroup);
              setTrialModel("");
            }}
          >
            <option value="language">文字请求配置</option>
            <option value="vision">视觉多模态配置</option>
          </select>
          <label htmlFor="model-trial-model">试用模型</label>
          <select
            id="model-trial-model"
            value={trialModel}
            onChange={(event) => setTrialModel(event.target.value)}
          >
            <option value="">当前已保存策略</option>
            {trialRoute === "vision" && <option value={FREE}>免费自动路由</option>}
            {trialOptions.map((model) => (
              <option key={model.id} value={model.id}>
                {model.name || model.id}
              </option>
            ))}
          </select>
          <label htmlFor="model-trial-prompt">试用文本</label>
          <textarea
            id="model-trial-prompt"
            value={prompt}
            maxLength={2000}
            rows={3}
            placeholder="例如：用一句话介绍你擅长的任务。"
            onChange={(event) => setPrompt(event.target.value)}
          />
          <small>
            {prompt.length} / 2000 字符。使用当前保存的免费优先策略时，失败可能回退付费。
          </small>
          <div className="model-toolbar">
            <button
              type="submit"
              className="primary"
              disabled={
                !(trialModel ? settings?.key_configured : configured) || trying || !prompt.trim()
              }
            >
              {trying ? "正在试用…" : "发送试用"}
            </button>
          </div>
        </form>
        <div aria-live="polite" className="model-trials">
          {snapshot?.trials.map((trial) => (
            <article key={trial.id} className="model-card">
              <strong>{trial.status === "completed" ? "试用完成" : "试用失败"}</strong>
              <small>
                {date(trial.created_at)} ·{" "}
                {trial.origin === "development" ? "开发测试" : "我的试用"}
                {trial.route
                  ? ` · ${trial.route === "vision" ? "视觉配置（文本试用）" : "文字配置"}`
                  : ""}
              </small>
              <p className="model-muted">{trial.prompt}</p>
              {trial.text && <pre className="model-response">{trial.text}</pre>}
              {trial.error && <p role="alert">{trial.error}</p>}
              <dl>
                <div>
                  <dt>请求模型</dt>
                  <dd>{trial.usage?.requested_model || "未知"}</dd>
                </div>
                <div>
                  <dt>实际模型</dt>
                  <dd>{trial.usage?.model || "未知"}</dd>
                </div>
                <div>
                  <dt>付费回退</dt>
                  <dd>
                    {trial.usage?.fallback === true
                      ? "已回退付费模型"
                      : trial.usage?.fallback === false
                        ? "未发生付费回退"
                        : "未知"}
                  </dd>
                </div>
                <div>
                  <dt>费用</dt>
                  <dd>
                    {typeof trial.usage?.cost_usd === "number"
                      ? `$${trial.usage.cost_usd.toLocaleString("en-US", { maximumFractionDigits: 8 })}`
                      : "费用未知"}
                  </dd>
                </div>
                <div>
                  <dt>耗时</dt>
                  <dd>
                    {typeof trial.usage?.elapsed_seconds === "number"
                      ? `${trial.usage.elapsed_seconds.toFixed(2)} 秒`
                      : "未知"}
                  </dd>
                </div>
                <div>
                  <dt>输入 / 输出 token</dt>
                  <dd>
                    {trial.usage?.prompt_tokens ?? "未知"} /{" "}
                    {trial.usage?.completion_tokens ?? "未知"}
                  </dd>
                </div>
              </dl>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}
