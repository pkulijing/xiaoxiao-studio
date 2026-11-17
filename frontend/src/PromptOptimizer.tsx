import { useEffect, useRef, useState } from "react";
import { type ImageFile, request } from "./api";

export type OptimizationTask =
  | "image"
  | "edit"
  | "video"
  | "long_video"
  | "storyboard"
  | "lip_sync"
  | "music"
  | "voice_design"
  | "voice_expression"
  | "live_topic"
  | "persona";
export type OptimizationParameters = {
  aspect?: string;
  seconds?: number;
  total_seconds?: number;
  segment_count?: number;
  continuity?: string;
  music_mode?: string;
  bpm?: number;
  language?: string;
  music_key?: string;
  signature?: string;
  voice_mode?: string;
};
export type OptimizationResult = { text: string; model: string; disable_native_expansion: boolean };
type Props = {
  id: string;
  label: string;
  value: string;
  task: OptimizationTask;
  model: string;
  onChange: (value: string) => void;
  csrf?: string | null;
  parameters?: OptimizationParameters;
  images?: ImageFile[];
  contextKey?: string;
  disabled?: boolean;
  onApplied?: (result: OptimizationResult) => (() => void) | undefined;
};

export function PromptOptimizer({
  id,
  label,
  value,
  task,
  model,
  onChange,
  csrf = null,
  parameters = {},
  images = [],
  contextKey = "",
  disabled = false,
  onApplied,
}: Props) {
  const [mode, setMode] = useState("preserve");
  const context = JSON.stringify({
    task,
    model,
    parameters,
    images: images.map(({ id, deleted }) => ({ id, deleted })),
    contextKey,
  });
  const snapshot = JSON.stringify({ context, value, mode });
  const latest = useRef(snapshot);
  latest.current = snapshot;
  const controller = useRef<AbortController | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [candidate, setCandidate] = useState<{
    text: string;
    snapshot: string;
    result: OptimizationResult;
  } | null>(null);
  const [undo, setUndo] = useState<{
    original: string;
    applied: string;
    context: string;
    effect?: () => void;
  } | null>(null);

  useEffect(() => {
    void snapshot;
    controller.current?.abort();
    controller.current = null;
    setPending(false);
    return () => {
      controller.current?.abort();
      controller.current = null;
    };
  }, [snapshot]);

  async function optimize() {
    if (disabled || pending || !value.trim()) return;
    const abort = new AbortController();
    controller.current?.abort();
    controller.current = abort;
    const current = () =>
      controller.current === abort && !abort.signal.aborted && latest.current === snapshot;
    setPending(true);
    setError("");
    setNotice("");
    setCandidate(null);
    try {
      const capabilities = await request<{
        available: boolean;
        vision_available: boolean;
        reason?: string;
      }>("/prompts/capabilities", null, { signal: abort.signal });
      if (!current()) return;
      if (!capabilities.available) throw new Error(capabilities.reason || "尚未配置服务端 LLM");
      if (images.length && !capabilities.vision_available)
        throw new Error("当前 LLM 未确认视觉能力，请配置支持看图的模型");
      const result = await request<OptimizationResult>("/prompts/optimize", csrf, {
        method: "POST",
        signal: abort.signal,
        body: JSON.stringify({
          task,
          model,
          text: value,
          mode,
          parameters,
          image_ids: images.map((image) => image.id),
        }),
      });
      if (!current()) return;
      if (typeof result?.text !== "string" || !result.text.trim())
        throw new Error("优化结果为空，请重试");
      setCandidate({ text: result.text, snapshot, result });
    } catch (error) {
      if (current()) setError(error instanceof Error ? error.message : "Prompt 优化失败，原文保留");
    } finally {
      if (current()) {
        controller.current = null;
        setPending(false);
      }
    }
  }

  const fresh = candidate?.snapshot === snapshot;
  const limit =
    task === "persona"
      ? 4000
      : task.startsWith("voice_")
        ? 1000
        : ["music", "long_video", "storyboard"].includes(task)
          ? 2000
          : 8000;
  const candidateLines =
    task === "storyboard"
      ? (candidate?.text.split(/\r?\n/).map((line) => line.trim()) ?? [])
      : [candidate?.text.trim() ?? ""];
  const validCandidate =
    candidateLines.every((line) => line.length > 0 && line.length <= limit) &&
    (task !== "storyboard" || candidateLines.length === parameters.segment_count);
  const restorable = undo && value === undo.applied && context === undo.context;
  return (
    <section className="prompt-optimizer" aria-label={`${label} Prompt 优化`}>
      <div className="prompt-optimizer-actions">
        <label className="sr-only" htmlFor={`${id}-optimize-mode`}>
          {label}优化方式
        </label>
        <select
          id={`${id}-optimize-mode`}
          value={mode}
          disabled={disabled}
          onChange={(event) => setMode(event.target.value)}
        >
          <option value="preserve">保留原意</option>
          <option value="creative">补充创意</option>
        </select>
        <button
          type="button"
          aria-label={`优化${label} Prompt`}
          disabled={disabled || pending || !value.trim() || images.some((image) => image.deleted)}
          onClick={() => void optimize()}
        >
          {pending ? "正在优化…" : "优化 Prompt"}
        </button>
        {pending && (
          <button
            type="button"
            onClick={() => {
              controller.current?.abort();
              controller.current = null;
              setPending(false);
              setNotice("已取消，原文保留。");
            }}
          >
            取消优化
          </button>
        )}
      </div>
      {images.length > 0 && (
        <p className="hint">
          结合{images.map((image, index) => `图${index + 1}「${image.name}」`).join("、")}
          优化；图片会发送至已配置的 LLM。
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {notice && <output className="hint">{notice}</output>}
      {candidate && (
        <div className="prompt-optimizer-preview">
          <label htmlFor={`${id}-optimized`}>{label}优化候选</label>
          <textarea
            id={`${id}-optimized`}
            rows={5}
            value={candidate.text}
            onChange={(event) => setCandidate({ ...candidate, text: event.target.value })}
          />
          {!fresh && <p className="hint">原文、任务或素材已变化，请重新优化。</p>}
          {!validCandidate && <p className="hint">候选超出当前字段长度或分镜段数限制，请修改。</p>}
          <button
            type="button"
            disabled={disabled || !fresh || !validCandidate}
            onClick={() => {
              if (!fresh || !validCandidate) return;
              const effect = onApplied?.({ ...candidate.result, text: candidate.text });
              setUndo({ original: value, applied: candidate.text, context, effect });
              onChange(candidate.text);
              setCandidate(null);
              setNotice(
                candidate.result.disable_native_expansion
                  ? "已采用；H3 原生扩写已关闭，避免重复扩写。"
                  : "已采用，可继续编辑或提交生成。",
              );
            }}
          >
            采用
          </button>
          <button type="button" onClick={() => setCandidate(null)}>
            放弃候选
          </button>
        </div>
      )}
      {undo && (
        <button
          type="button"
          disabled={disabled || !restorable}
          onClick={() => {
            if (!restorable) return;
            onChange(undo.original);
            undo.effect?.();
            setUndo(null);
            setNotice("已恢复原文。");
          }}
        >
          恢复原文
        </button>
      )}
    </section>
  );
}
