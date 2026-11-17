import { type ReactNode, useEffect, useRef, useState } from "react";
import { AudioPlayer } from "./AudioPlayer";
import { type ImageFile, isAudio, type Job, request } from "./api";
import { ChatVoiceReference } from "./ChatVoiceReference";
import { PromptOptimizer } from "./PromptOptimizer";
import { type JobPayload, readStored } from "./storage";

type Capabilities = {
  available: boolean;
  reason?: string;
  llm_available: boolean;
  llm_reason?: string;
};
type Draft = {
  prompt: string;
  instruct: string;
  source: "text" | "llm";
  language: string;
  mode: "reference" | "description";
  reference: ImageFile | null;
  referenceText: string;
  referenceInstruct: string;
};

export function LiveAvatarComposer({
  disabled,
  image,
  imageInput,
  onSubmit,
  csrf = null,
}: {
  disabled: boolean;
  image: ImageFile | null;
  imageInput: ReactNode;
  onSubmit: (payload: Omit<JobPayload, "id">) => Promise<void>;
  csrf?: string | null;
}) {
  const [draft, setDraft] = useState<Draft>(() => ({
    prompt: "",
    instruct: "成年女性，温柔清晰，语速中等，自然聊天，句间短暂停顿。",
    source: "text",
    language: "Chinese",
    mode: "description",
    reference: null,
    referenceText: "",
    referenceInstruct: "",
    ...readStored<Draft>("live-avatar-draft"),
  }));
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    request<Capabilities>("/live-avatars/capabilities", null, { signal: abort.signal })
      .then((value) => {
        if (!abort.signal.aborted) setCapabilities(value);
      })
      .catch((error) => {
        if (!abort.signal.aborted)
          setError(error instanceof Error ? error.message : "无法读取口播能力");
      });
    return () => abort.abort();
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem("live-avatar-draft", JSON.stringify(draft));
    } catch {
      /* 保存失败不阻止本次口播。 */
    }
  }, [draft]);
  const patch = (value: Partial<Draft>) => setDraft((old) => ({ ...old, ...value }));
  const referenceOK =
    draft.reference &&
    isAudio(draft.reference) &&
    !draft.reference.deleted &&
    typeof draft.reference.duration === "number" &&
    draft.reference.duration >= 0.3 &&
    draft.reference.duration <= 30 &&
    draft.referenceText.trim();
  const instruct = draft.mode === "reference" ? draft.referenceInstruct : draft.instruct;
  const ready =
    capabilities?.available &&
    image &&
    !image.deleted &&
    draft.prompt.trim() &&
    (draft.mode === "reference" ? referenceOK : instruct.trim()) &&
    (draft.source === "text" || capabilities.llm_available);
  return (
    <section aria-label="持续口播设置">
      <p className="hint">声音：Breeze TTS 2 · 画面：SoulX-FlashHead Lite</p>
      {imageInput}
      <p className="hint">
        输入正文，逐句生成同一声音与人物画面；每完成一批就能播放。图片等比留边到方形，保留完整人物。
      </p>
      <label htmlFor="live-source">文字来源</label>
      <select
        id="live-source"
        value={draft.source}
        disabled={disabled}
        onChange={(event) =>
          setDraft({ ...draft, source: event.target.value === "llm" ? "llm" : "text" })
        }
      >
        <option value="text">直接朗读正文</option>
        <option value="llm" disabled={!capabilities?.llm_available}>
          LLM按主题生成{capabilities?.llm_available ? "" : "（尚未配置）"}
        </option>
      </select>
      <label htmlFor="live-prompt">{draft.source === "text" ? "口播正文" : "口播主题与要求"}</label>
      <textarea
        id="live-prompt"
        value={draft.prompt}
        maxLength={8000}
        disabled={disabled}
        onChange={(event) => setDraft({ ...draft, prompt: event.target.value })}
        placeholder="写下想说的话，可以超过单段15秒；使用自然标点分句。"
      />
      {draft.source === "llm" && (
        <PromptOptimizer
          id="live-prompt"
          label="口播主题与要求"
          value={draft.prompt}
          onChange={(prompt) => patch({ prompt })}
          task="live_topic"
          model="llm"
          csrf={csrf}
          disabled={disabled}
          parameters={{ language: draft.language }}
        />
      )}
      <label htmlFor="live-voice-mode">口播声音来源</label>
      <select
        id="live-voice-mode"
        value={draft.mode}
        disabled={disabled}
        onChange={(event) =>
          patch({ mode: event.target.value === "reference" ? "reference" : "description" })
        }
      >
        <option value="reference">参考音频克隆</option>
        <option value="description">文字设计音色</option>
      </select>
      {draft.mode === "reference" && (
        <ChatVoiceReference
          csrf={csrf}
          idPrefix="live"
          referenceLabel="口播参考音"
          reference={draft.reference}
          text={draft.referenceText}
          disabled={disabled}
          onSelect={(reference) =>
            setDraft((old) => ({
              ...old,
              reference,
              referenceText: old.reference?.id === reference?.id ? old.referenceText : "",
            }))
          }
          onText={(referenceText) => patch({ referenceText })}
        />
      )}
      <label htmlFor="live-voice">
        {draft.mode === "reference" ? "口播表达补充（可选）" : "口播音色描述"}
      </label>
      <textarea
        id="live-voice"
        value={instruct}
        maxLength={1000}
        disabled={disabled}
        onChange={(event) =>
          patch(
            draft.mode === "reference"
              ? { referenceInstruct: event.target.value }
              : { instruct: event.target.value },
          )
        }
      />
      <PromptOptimizer
        id="live-voice"
        label="口播声音指令"
        value={instruct}
        onChange={(value) =>
          patch(draft.mode === "reference" ? { referenceInstruct: value } : { instruct: value })
        }
        task={draft.mode === "reference" ? "voice_expression" : "voice_design"}
        model="breeze2"
        csrf={csrf}
        disabled={disabled}
        parameters={{ voice_mode: draft.mode, language: draft.language }}
        contextKey={draft.reference?.id}
      />
      <label htmlFor="live-language">口播语言</label>
      <select
        id="live-language"
        value={draft.language}
        disabled={disabled}
        onChange={(event) => setDraft({ ...draft, language: event.target.value })}
      >
        <option value="Chinese">中文</option>
        <option value="English">English</option>
      </select>
      <p className="hint">
        {draft.mode === "reference"
          ? "整段口播使用选定的声音参考。"
          : "首句的声音用于后续句子参考。"}
        首次加载和预热可能需要数十秒；开始后先缓冲约6秒。持续速度与接缝表现仍需结合素材检查。
      </p>
      {draft.source === "llm" && (
        <p className="hint">主题会发送到服务端配置的LLM服务；人物图片和本地音频不随主题发送。</p>
      )}
      {!capabilities?.llm_available && (
        <p className="hint">{capabilities?.llm_reason ?? "LLM未配置时仍可直接朗读正文。"}</p>
      )}
      {(error || capabilities?.reason) && <p role="alert">{error || capabilities?.reason}</p>}
      <button
        type="button"
        className="primary generate"
        disabled={disabled || !ready}
        onClick={() => {
          if (ready && !disabled)
            void onSubmit({
              workflow: "live_avatar",
              audio_model: "breeze2",
              prompt: draft.prompt,
              instruct,
              voice_mode: draft.mode,
              reference_text: draft.mode === "reference" ? draft.referenceText : "",
              language: draft.language,
              live_source: draft.source,
              aspect: "square",
              seed: 42,
              target_id: image.id,
              reference_id: draft.mode === "reference" ? (draft.reference?.id ?? null) : null,
              fast: false,
            });
        }}
      >
        开始持续口播
      </button>
    </section>
  );
}

export function LiveAvatarPlayer({
  job,
  onStop,
  disabled,
  initialBuffer = 5,
  autoStart = false,
  chat = false,
}: {
  job: Job;
  onStop: () => void;
  disabled: boolean;
  initialBuffer?: number;
  autoStart?: boolean;
  chat?: boolean;
}) {
  const [index, setIndex] = useState(0);
  const [armed, setArmed] = useState(autoStart);
  const [buffering, setBuffering] = useState(true);
  const [hasPlayed, setHasPlayed] = useState(false);
  const [waits, setWaits] = useState(0);
  const [played, setPlayed] = useState(0);
  const [blocked, setBlocked] = useState("");
  const refs = useRef<(HTMLVideoElement | null)[]>([]);
  const active = ["submitting", "queued", "running", "unknown"].includes(job.status);
  const visible = new Set(job.outputs.filter((file) => !file.deleted).map((file) => file.id));
  const chunks = (job.live_chunks ?? []).filter((chunk) => visible.has(chunk.file_id));
  const current = chunks[index];
  const slot = index % 2;
  const bufferSeconds = chunks.slice(index).reduce((sum, chunk) => sum + chunk.seconds, 0);
  const ready = !buffering || !active || bufferSeconds >= initialBuffer;
  const currentId = current?.file_id;
  useEffect(() => {
    if (!armed || !ready || !currentId) return;
    const video = refs.current[slot];
    if (!video) return;
    let cancelled = false;
    video.muted = false;
    void video
      .play()
      .then(() => {
        if (!cancelled) {
          setBuffering(false);
          setHasPlayed(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setBlocked("浏览器暂停了自动播放，请点击继续播放。");
          setArmed(false);
        }
      });
    return () => {
      cancelled = true;
      video.pause();
    };
  }, [armed, ready, currentId, slot]);
  useEffect(() => {
    const videos = refs.current.slice();
    return () => {
      for (const video of videos) {
        if (video) {
          video.pause();
          video.removeAttribute("src");
          video.load();
        }
      }
    };
  }, []);
  const finished = !current && !active && index > 0;
  const status = finished
    ? "播放结束"
    : armed && (!current || !ready)
      ? "等待新片段，正在缓冲…"
      : armed
        ? "连续播放中"
        : hasPlayed
          ? "已暂停"
          : chat
            ? "回答片段就绪后可播放"
            : "缓冲约6秒后可开始播放";
  const phase: Record<string, string> = {
    loading: "准备会话",
    loading_video: "加载人物模型",
    loading_voice: "加载声音模型",
    preparing_reference: "准备声音参考",
    speech: "生成本句声音",
    video: "生成本句画面",
    generating: "生成中，片段陆续到达",
    merging: "整理完整成片",
    completed: "生成完成",
    failed: "生成中断，已有片段保留",
    stopping: "正在停止",
    stopped: "已停止，已有片段保留",
    interrupted: "会话已中断，已有片段保留",
  };
  return (
    <section aria-label={chat ? "数字人回答播放" : "持续口播播放"}>
      <p className="hint">
        声音：{job.audio_model === "breeze2" ? "Breeze TTS 2" : "Ming 3.0 · 早期验证"} ·
        画面：SoulX-FlashHead Lite
      </p>
      {!chat && (
        <details>
          <summary>本次口播声音</summary>
          <p>声音来源：{job.voice_mode === "reference" ? "参考音频克隆" : "文字设计音色"}</p>
          {job.voice_mode === "reference" ? (
            <>
              <p>{job.inputs.find((file) => file.id === job.reference_id)?.name ?? "声音参考"}</p>
              {job.reference_id &&
                job.inputs.some((file) => file.id === job.reference_id && !file.deleted) && (
                  <AudioPlayer id={job.reference_id} label="本次口播参考音试听" />
                )}
              <p>参考音实际文字：{job.reference_text}</p>
              {job.instruct && <p>口播表达补充：{job.instruct}</p>}
            </>
          ) : (
            <p>{job.instruct ?? "历史音色描述未记录"}</p>
          )}
        </details>
      )}
      <p>
        {phase[job.live_phase ?? ""] ?? "持续口播"} · 已完成 {chunks.length} 段 /{" "}
        {(job.seconds ?? 0).toFixed(1)} 秒
      </p>
      <output aria-live="polite">{blocked || status}</output>
      {[0, 1].map((number) => {
        const chunk = chunks[number === slot ? index : index + 1];
        return (
          <div key={number} hidden={number !== slot || !chunk}>
            <video
              ref={(element) => {
                refs.current[number] = element;
              }}
              src={chunk ? `/api/files/${chunk.file_id}` : undefined}
              aria-label={number === slot ? "连续口播画面" : "下个口播片段"}
              playsInline
              preload="auto"
              muted={number !== slot}
              onEnded={() => {
                if (number !== slot || !armed) return;
                const next = index + 1;
                if (!chunks[next] && active) {
                  setWaits((value) => value + 1);
                  setBuffering(true);
                }
                setIndex(next);
              }}
              onTimeUpdate={(event) => {
                if (number === slot)
                  setPlayed(
                    chunks.slice(0, index).reduce((sum, part) => sum + part.seconds, 0) +
                      event.currentTarget.currentTime,
                  );
              }}
            />
          </div>
        );
      })}
      <p className="hint">
        已播放 {played.toFixed(1)} 秒 · 等待补片 {waits} 次。分块衔接可能有短暂停顿。
      </p>
      <button
        type="button"
        disabled={disabled || !current || (!armed && !ready)}
        onClick={() => {
          setBlocked("");
          setArmed((value) => !value);
        }}
      >
        {armed ? "暂停播放" : hasPlayed ? "继续播放" : "开始连续播放"}
      </button>
      {finished && (
        <button
          type="button"
          onClick={() => {
            setIndex(0);
            setArmed(false);
            setBuffering(true);
            setPlayed(0);
            setHasPlayed(false);
          }}
        >
          从头播放
        </button>
      )}
      {active && (
        <button type="button" disabled={disabled || job.stop_requested} onClick={onStop}>
          {chat ? "打断回答" : "停止生成口播"}
        </button>
      )}
      {job.first_chunk_seconds != null && (
        <p className="hint">
          本次首片等待 {job.first_chunk_seconds.toFixed(1)} 秒（含加载和预热）。
        </p>
      )}
      {job.spoken_text && (
        <details>
          <summary>已生成口播正文</summary>
          <p style={{ whiteSpace: "pre-wrap" }}>{job.spoken_text}</p>
        </details>
      )}
      {chunks.length > 0 && (
        <details>
          <summary>逐段下载</summary>
          {chunks.map((chunk) => (
            <p key={chunk.file_id}>
              <a href={`/api/files/${chunk.file_id}?download=true`}>
                下载第 {chunk.index + 1} 段 · {chunk.seconds.toFixed(2)} 秒
              </a>
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
