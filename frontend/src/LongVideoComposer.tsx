import { type ReactNode, useEffect, useState } from "react";
import type { ImageFile, Job, VideoModel } from "./api";
import { PromptOptimizer } from "./PromptOptimizer";
import { type JobPayload, readStored } from "./storage";
import { VideoOptions, videoModelNames } from "./VideoOptions";

type Draft = {
  video_model: VideoModel;
  seed: number | null;
  segment_seconds?: number[];
  segment_prompts?: { id: string; prompt: string }[];
  prompt: string;
  storyboard: string;
  duration: number;
  seconds: number;
  continuity: "tail" | "reference";
};

function fromJob(job: Job): Draft {
  const segments = job.segments ?? [];
  const prompts = segments.map((segment) => segment.prompt ?? job.prompt);
  const multiline = prompts.some((prompt) => /[\r\n]/.test(prompt));
  return {
    video_model: job.video_model === "sulphur3_int8" ? "sulphur3_int8" : "h3",
    seed: job.seed,
    prompt: segments[0]?.prompt ?? job.prompt,
    storyboard: multiline ? "" : prompts.join("\n"),
    segment_prompts: multiline
      ? prompts.map((prompt, index) => ({ id: `${job.id}-${index}`, prompt }))
      : undefined,
    duration: segments.reduce((sum, segment) => sum + segment.seconds, 0),
    seconds: segments[0]?.seconds ?? 5,
    segment_seconds: segments.map((segment) => segment.seconds),
    continuity: job.continuity === "reference" ? "reference" : "tail",
  };
}

export function LongVideoComposer({
  csrf = null,
  disabled,
  image,
  imageInput,
  onSubmit,
  initialJob = null,
}: {
  csrf?: string | null;
  disabled: boolean;
  image: ImageFile | null;
  imageInput: ReactNode;
  onSubmit: (payload: Omit<JobPayload, "id">) => Promise<void>;
  initialJob?: Job | null;
}) {
  const [draft, setDraft] = useState<Draft>(() => {
    if (initialJob?.segments?.length) return fromJob(initialJob);
    const saved = readStored<Partial<Draft>>("long-video-draft");
    return {
      video_model: saved?.video_model === "sulphur3_int8" ? "sulphur3_int8" : "h3",
      seed: saved?.seed ?? null,
      segment_seconds: saved?.segment_seconds,
      segment_prompts: saved?.segment_prompts,
      prompt: saved?.prompt ?? "",
      storyboard: saved?.storyboard ?? "",
      duration: saved?.duration ?? 30,
      seconds: saved?.seconds ?? 5,
      continuity: saved?.continuity === "reference" ? "reference" : "tail",
    };
  });
  useEffect(() => {
    if (initialJob?.segments?.length) setDraft(fromJob(initialJob));
  }, [initialJob]);
  useEffect(() => {
    try {
      localStorage.setItem("long-video-draft", JSON.stringify(draft));
    } catch {
      /* 草稿写入失败不阻止提交。 */
    }
  }, [draft]);
  const [videoReady, setVideoReady] = useState(false);
  const count = draft.segment_seconds?.length ?? draft.duration / draft.seconds;
  const mixed = Boolean(draft.segment_seconds?.some((seconds) => seconds !== draft.seconds));
  const shots =
    draft.segment_prompts?.map((segment) => segment.prompt) ??
    draft.storyboard
      .split("\n")
      .map((value) => value.trim())
      .filter(Boolean);
  const error =
    !Number.isInteger(count) || count < 1
      ? "目标时长须为单段时长的整数倍，请重新选择时长。"
      : shots.length && shots.length !== count
        ? `当前需要 ${count} 段描述，每行一段；留空则逐段复用共用描述。`
        : "";
  const segmentError = shots.some((shot) => !shot.trim() || shot.length > 2000);
  const ready =
    image &&
    !image.deleted &&
    !error &&
    !segmentError &&
    (draft.video_model === "h3" || videoReady) &&
    (shots.length || draft.prompt.trim());
  return (
    <section aria-label="分段长视频设置">
      {imageInput}
      <VideoOptions
        model={draft.video_model}
        steps={20}
        onSteps={() => {}}
        onReady={setVideoReady}
        disabled={disabled}
        workflow="long_video"
        onModel={(model) => {
          setVideoReady(false);
          setDraft({ ...draft, video_model: model });
        }}
      />
      <label htmlFor="long-prompt">共用动作描述</label>
      <textarea
        id="long-prompt"
        value={draft.prompt}
        maxLength={2000}
        disabled={disabled}
        onChange={(event) => setDraft({ ...draft, prompt: event.target.value })}
        placeholder="描述人物动作、场景、镜头与声音；所有片段共用。"
      />
      <PromptOptimizer
        id="long-prompt"
        label="共用动作描述"
        value={draft.prompt}
        onChange={(prompt) => setDraft({ ...draft, prompt })}
        task="long_video"
        model="h3"
        csrf={csrf}
        disabled={disabled || !image || count > 30}
        images={image ? [image] : []}
        parameters={{
          seconds: draft.seconds,
          total_seconds: draft.duration,
          continuity: draft.continuity,
        }}
      />
      <label htmlFor="long-duration">目标时长</label>
      <select
        id="long-duration"
        value={draft.duration}
        disabled={disabled}
        onChange={(event) =>
          setDraft({
            ...draft,
            duration: Number(event.target.value),
            segment_seconds: undefined,
            segment_prompts: undefined,
          })
        }
      >
        {Array.from(new Set([10, 30, 60, 120, 180, 300, draft.duration]))
          .sort((a, b) => a - b)
          .map((seconds) => (
            <option key={seconds} value={seconds}>
              {seconds} 秒
            </option>
          ))}
      </select>
      <label htmlFor="long-seconds">单段时长</label>
      <select
        id="long-seconds"
        value={mixed ? "mixed" : draft.seconds}
        disabled={disabled}
        onChange={(event) =>
          setDraft({
            ...draft,
            seconds: Number(event.target.value),
            segment_seconds: undefined,
            segment_prompts: undefined,
          })
        }
      >
        {mixed && (
          <option value="mixed" disabled>
            沿用历史各段时长
          </option>
        )}
        <option value={5}>5 秒</option>
        <option value={10}>10 秒</option>
      </select>
      <label htmlFor="long-continuity">画面衔接</label>
      <select
        id="long-continuity"
        value={draft.continuity}
        disabled={disabled}
        onChange={(event) =>
          setDraft({ ...draft, continuity: event.target.value === "tail" ? "tail" : "reference" })
        }
      >
        <option value="tail">尾帧续接：下一段沿用前段最后一帧</option>
        <option value="reference">原图首尾锚定：每段首尾以原图为条件</option>
      </select>
      <details>
        <summary>逐段分镜</summary>
        {draft.segment_prompts ? (
          <>
            <p className="hint">已保留历史各段的完整描述，段内换行不会拆成新分镜。</p>
            {draft.segment_prompts.map(({ id, prompt: text }, index) => (
              <div key={id}>
                <label htmlFor={`long-segment-${index}`}>第 {index + 1} 段描述</label>
                <textarea
                  id={`long-segment-${index}`}
                  value={text}
                  maxLength={2000}
                  disabled={disabled}
                  onChange={(event) =>
                    setDraft({
                      ...draft,
                      segment_prompts: draft.segment_prompts?.map((segment) =>
                        segment.id === id ? { ...segment, prompt: event.target.value } : segment,
                      ),
                    })
                  }
                />
              </div>
            ))}
          </>
        ) : (
          <>
            <label htmlFor="long-storyboard">逐段分镜描述</label>
            <textarea
              id="long-storyboard"
              value={draft.storyboard}
              disabled={disabled}
              onChange={(event) => setDraft({ ...draft, storyboard: event.target.value })}
              placeholder={`每行一段，当前需要 ${count} 行；留空使用共用描述。`}
            />
            <PromptOptimizer
              id="long-storyboard"
              label="逐段分镜"
              value={draft.storyboard}
              onChange={(storyboard) => setDraft({ ...draft, storyboard })}
              task="storyboard"
              model="h3"
              csrf={csrf}
              disabled={disabled || !image || count > 30 || Boolean(error)}
              images={image ? [image] : []}
              parameters={{
                seconds: draft.seconds,
                total_seconds: draft.duration,
                segment_count: count,
                continuity: draft.continuity,
              }}
            />
          </>
        )}
      </details>
      <p className="hint">
        共 {count} 段，{draft.duration}{" "}
        秒。逐段生成可在关闭页面后继续。尾帧续接重做一段时，其后依赖片段也会重新生成；原图锚定仅重做选中段。
      </p>
      <p className="hint">生成速度慢于播放；段间外观、动作和原生声音可能变化，请检查接缝。</p>
      <p className="hint">
        {draft.continuity === "tail"
          ? "长时间尾帧续接实测会累积纹理变化。固定人物和构图时可选原图首尾锚定。"
          : "首尾锚定约束每段回到原图姿态，可能出现重复动作。"}
      </p>
      {error && <p role="alert">{error}</p>}
      {segmentError && <p role="alert">每段须填写 1–2000 字描述。</p>}
      {count > 30 && <p role="alert">最多 30 段，请缩短目标时长或选择 10 秒一段。</p>}
      <button
        type="button"
        className="primary generate"
        disabled={disabled || !ready || count > 30}
        onClick={() => {
          if (!ready || disabled || count > 30) return;
          void onSubmit({
            workflow: "long_video",
            video_model: draft.video_model,
            prompt: draft.prompt,
            aspect: "square",
            seed: draft.seed,
            target_id: image.id,
            reference_id: null,
            fast: false,
            continuity: draft.continuity,
            segments: Array.from({ length: count }, (_, index) => ({
              prompt: shots[index] ?? draft.prompt.trim(),
              seconds: draft.segment_seconds?.[index] ?? draft.seconds,
            })),
          });
        }}
      >
        生成分段长视频
      </button>
    </section>
  );
}

export function LongVideoControls({
  job,
  disabled,
  onAction,
}: {
  job: Job;
  disabled: boolean;
  onAction: (action: "stop" | "resume" | "redo", index?: number) => Promise<void>;
}) {
  const active = ["submitting", "queued", "running", "unknown"].includes(job.status);
  return (
    <section aria-label="分段进度">
      <p>
        {job.segments?.filter((row) => row.status === "completed").length ?? 0}/
        {job.segments?.length ?? 0} 段已生成 · 总长 {job.seconds} 秒 ·{" "}
        {videoModelNames[job.video_model ?? "h3"]} · {job.video_steps ?? 20}步
      </p>
      {job.segments?.map((row) => (
        <div key={row.index}>
          <span>
            第 {row.index + 1} 段 · {row.seconds} 秒 ·{" "}
            {(
              {
                pending: "等待生成",
                submitting: "正在提交",
                queued: "排队中",
                running: "生成中",
                completed: "已生成",
                failed: "失败",
                unknown: "待核对",
              } as Record<string, string>
            )[row.status] ?? "处理中"}
          </span>
          <button
            type="button"
            disabled={disabled || active || !["failed", "completed"].includes(job.status)}
            onClick={() => void onAction("redo", row.index)}
          >
            重做第 {row.index + 1} 段
          </button>
        </div>
      ))}
      {active ? (
        <button type="button" disabled={disabled} onClick={() => void onAction("stop")}>
          完成当前段后停止
        </button>
      ) : (
        job.status === "failed" && (
          <button type="button" disabled={disabled} onClick={() => void onAction("resume")}>
            继续生成或重新合并
          </button>
        )
      )}
      {job.final_id && (
        <p>
          <a href={`/api/files/${job.final_id}?download=true`}>下载合并成片</a>
        </p>
      )}
    </section>
  );
}
