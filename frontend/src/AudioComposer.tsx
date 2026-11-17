import { useEffect, useRef, useState } from "react";
import { Assets } from "./Assets";
import { AudioPlayer } from "./AudioPlayer";
import { AudioReferenceMaker } from "./AudioReferenceMaker";
import { type AudioModel, type ImageFile, isAudio, request } from "./api";
import { uploadAudioSource } from "./audioSourceUpload";
import { PromptOptimizer } from "./PromptOptimizer";
import { type JobPayload, readStored } from "./storage";

type Draft = {
  workflow: "tts" | "voice_convert";
  model: string;
  text: string;
  language: string;
  voice: string;
  instruct: string;
  referenceText: string;
  mode: string;
  source: ImageFile | null;
  reference: ImageFile | null;
};
function roleError(file: ImageFile | null, kind: "source" | "reference") {
  if (!file || file.deleted || !isAudio(file)) return "";
  if (typeof file.duration === "number" && file.duration > (kind === "source" ? 600 : 90))
    return kind === "source"
      ? "原录音最长 10 分钟，请先截取后上传。"
      : "目标参考音最长 90 秒，请用“制作参考音”截取，推荐 5–30 秒。";
  return "";
}
const initial: Draft = {
  workflow: "tts",
  model: "",
  text: "",
  language: "Chinese",
  voice: "",
  instruct: "",
  referenceText: "",
  mode: "",
  source: null,
  reference: null,
};
export function AudioComposer({
  csrf,
  disabled,
  onSubmit,
  onChanged,
  revision,
  onWorkflowChange,
}: {
  csrf: string | null;
  disabled: boolean;
  onSubmit: (payload: Omit<JobPayload, "id">) => Promise<void>;
  onChanged: () => void;
  revision: number;
  onWorkflowChange?: (workflow: "tts" | "voice_convert") => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => ({
    ...initial,
    ...readStored<Draft>("studio-audio-draft"),
  }));
  const draftRef = useRef(draft);
  useEffect(() => {
    onWorkflowChange?.(draft.workflow);
  }, [draft.workflow, onWorkflowChange]);
  draftRef.current = draft;
  const [models, setModels] = useState<AudioModel[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadKind, setUploadKind] = useState<"source" | "reference">("source");
  const [transcriptRetry, setTranscriptRetry] = useState(0);
  const [transcript, setTranscript] = useState<{
    id: string;
    loading: boolean;
    error: string;
  } | null>(null);
  const [makingReference, setMakingReference] = useState(false);
  const [picker, setPicker] = useState<"source" | "reference" | null>(null);
  const controller = useRef<AbortController | null>(null);
  const alive = useRef(false);
  const uploadTimer = useRef<number | undefined>(undefined);
  const locked = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      controller.current?.abort();
      window.clearTimeout(uploadTimer.current);
    };
  }, []);
  useEffect(() => {
    localStorage.setItem("studio-audio-draft", JSON.stringify(draft));
  }, [draft]);
  useEffect(() => {
    void retry;
    const abort = new AbortController();
    let current = true;
    setLoading(true);
    setError("");
    request<{ models: AudioModel[] }>("/audio/models", null, { signal: abort.signal })
      .then((data) => {
        if (current) {
          setModels(data.models);
          setDraft((old) => {
            const selected =
              data.models.find((item) => item.id === old.model && item.workflow === old.workflow) ??
              data.models.find((item) => item.workflow === old.workflow && item.available) ??
              data.models.find((item) => item.workflow === old.workflow);
            return {
              ...old,
              model: selected?.id ?? "",
              language: selected?.capabilities.languages?.includes(old.language)
                ? old.language
                : (selected?.capabilities.languages?.[0] ?? "Chinese"),
              voice: selected?.capabilities.voices?.includes(old.voice)
                ? old.voice
                : (selected?.capabilities.voices?.[0] ?? ""),
              mode: selected?.capabilities.conversion_modes?.includes(old.mode)
                ? old.mode
                : (selected?.capabilities.conversion_modes?.[0] ?? ""),
            };
          });
        }
      })
      .catch((e: unknown) => {
        if (current) setError(e instanceof Error ? e.message : "模型列表加载失败");
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
      abort.abort();
    };
  }, [retry]);
  const patch = (value: Partial<Draft>) =>
    setDraft((old) => ({
      ...old,
      ...value,
      ...(Object.hasOwn(value, "reference") && value.reference?.id !== old.reference?.id
        ? { referenceText: "" }
        : {}),
    }));
  const model = models.find((item) => item.id === draft.model && item.workflow === draft.workflow);
  const caps = model?.capabilities;
  useEffect(() => {
    void transcriptRetry;
    const reference = draft.reference;
    if (
      draft.workflow !== "tts" ||
      !caps?.reference_text ||
      !reference ||
      reference.deleted ||
      roleError(reference, "reference") ||
      draftRef.current.referenceText.trim()
    ) {
      setTranscript(null);
      return;
    }
    const abort = new AbortController();
    let current = true;
    setTranscript({ id: reference.id, loading: true, error: "" });
    request<{ text: string }>(`/files/${encodeURIComponent(reference.id)}/transcript`, csrf, {
      method: "POST",
      signal: abort.signal,
    })
      .then((result) => {
        if (!current) return;
        if (!result.text.trim()) throw new Error("未识别到参考音文字，请重试识别。");
        setDraft((old) =>
          old.workflow === "tts" && old.reference?.id === reference.id && !old.referenceText.trim()
            ? { ...old, referenceText: result.text.trim() }
            : old,
        );
        setTranscript({ id: reference.id, loading: false, error: "" });
      })
      .catch((e: unknown) => {
        if (current)
          setTranscript({
            id: reference.id,
            loading: false,
            error: e instanceof Error ? e.message : "参考音识别失败",
          });
      });
    return () => {
      current = false;
      abort.abort();
    };
  }, [draft.reference, draft.workflow, caps?.reference_text, csrf, transcriptRetry]);
  const transcribing = Boolean(
    draft.workflow === "tts" && transcript?.loading && transcript.id === draft.reference?.id,
  );
  const sourceError = draft.workflow === "voice_convert" ? roleError(draft.source, "source") : "";
  const referenceError = caps?.reference_audio ? roleError(draft.reference, "reference") : "";
  const valid = Boolean(
    model?.available &&
      !sourceError &&
      !referenceError &&
      (draft.workflow === "tts"
        ? draft.text.trim()
        : draft.source && !draft.source.deleted && isAudio(draft.source)) &&
      (!caps?.reference_audio ||
        (caps.reference_audio_optional && !draft.reference) ||
        (draft.reference && !draft.reference.deleted && isAudio(draft.reference))) &&
      (!caps?.voice_design ||
        (caps.reference_audio && draft.reference && !draft.reference.deleted) ||
        draft.instruct.trim()) &&
      (!caps?.voices?.length || caps.voices.includes(draft.voice)) &&
      (!caps?.languages?.length || caps.languages.includes(draft.language)) &&
      (!caps?.conversion_modes?.length || caps.conversion_modes.includes(draft.mode)),
  );
  let validationHint = transcribing ? "正在识别参考音，完成后即可生成，无需手填文字。" : "";
  if (!valid && model?.available) {
    if (sourceError || referenceError) {
      validationHint = sourceError || referenceError;
    } else if (draft.workflow === "tts" && !draft.text.trim()) {
      validationHint = "请填写要朗读的台词。";
    } else if (draft.workflow === "voice_convert" && (!draft.source || draft.source.deleted)) {
      validationHint = "请选择原录音。";
    } else if (caps?.reference_audio && !caps.reference_audio_optional && !draft.reference) {
      validationHint = "请选择目标参考音。";
    } else if (draft.reference?.deleted) {
      validationHint = "目标参考音已删除，请重新选择。";
    } else if (caps?.voice_design && !draft.reference && !draft.instruct.trim()) {
      validationHint = caps.reference_audio
        ? "请填写声音描述，或选择目标参考音。"
        : "请填写声音描述。";
    } else {
      validationHint = "请检查所选音频、语言和声音选项。";
    }
  }
  async function upload(file: File | undefined, kind: "source" | "reference") {
    if (!file || disabled || locked.current) return;
    if (!/\.(wav|mp3|flac)$/i.test(file.name)) {
      setError("请上传 WAV、MP3 或 FLAC 音频。");
      return;
    }
    const maxMiB = kind === "source" ? 200 : 20;
    if (file.size > maxMiB * 1024 * 1024) {
      setError(`${kind === "source" ? "原录音" : "目标参考音"}不能超过 ${maxMiB} MiB。`);
      return;
    }
    locked.current = true;
    setUploadKind(kind);
    setUploadProgress(null);
    setUploading(true);
    setError("");
    const abort = new AbortController();
    controller.current = abort;
    const timeout =
      kind === "reference" ? window.setTimeout(() => abort.abort(), 60_000) : undefined;
    uploadTimer.current = timeout;
    try {
      const body = new FormData();
      body.append("file", file);
      const result =
        kind === "source"
          ? await uploadAudioSource(file, csrf, abort.signal, (percent) => {
              if (alive.current && controller.current === abort) setUploadProgress(percent);
            })
          : await request<ImageFile>("/files", csrf, {
              method: "POST",
              body,
              signal: abort.signal,
            });
      if (alive.current && controller.current === abort && !abort.signal.aborted) {
        patch({ [kind]: result });
        onChanged();
      }
    } catch (e) {
      if (alive.current && controller.current === abort)
        setError(
          abort.signal.aborted
            ? "上传已取消，可以重新选择文件上传。"
            : e instanceof Error
              ? e.message
              : "上传失败",
        );
    } finally {
      window.clearTimeout(timeout);
      if (controller.current === abort) {
        controller.current = null;
        locked.current = false;
        if (alive.current) setUploading(false);
      }
    }
  }
  const input = (kind: "source" | "reference", label: string) => (
    <div className="upload-card">
      <label htmlFor={`audio-${kind}`} className="field-title">
        {label}
      </label>
      <input
        id={`audio-${kind}`}
        type="file"
        accept="audio/wav,audio/mpeg,audio/flac,.wav,.mp3,.flac"
        disabled={disabled || uploading}
        onChange={(e) => {
          void upload(e.target.files?.[0], kind);
          e.target.value = "";
        }}
      />
      <p className="hint">
        {kind === "source"
          ? "原录音：最长 10 分钟，最大 200 MiB。"
          : "目标参考音：最长 90 秒，最大 20 MiB，推荐 5–30 秒。"}
      </p>
      {draft[kind] && (
        <>
          <p>{draft[kind]?.name}</p>
          <AudioPlayer id={draft[kind]?.id ?? ""} label={label} />
          <button
            type="button"
            className="quiet"
            onClick={() => patch({ [kind]: null })}
            disabled={disabled || uploading}
          >
            移除选择
          </button>
        </>
      )}
      {kind === "reference" && (
        <button
          type="button"
          disabled={disabled || uploading}
          onClick={() => setMakingReference(true)}
        >
          制作参考音
        </button>
      )}
      <button
        type="button"
        className="reuse"
        onClick={() => setPicker(kind)}
        disabled={disabled || uploading}
      >
        从资产库选择{label}
      </button>
    </div>
  );
  return (
    <section className="panel composer audio-composer" aria-label="语音工作台">
      <h2>语音工作台</h2>
      <p className="muted">先听声音，再调整表演。纯音频实验，与图片和视频共用任务队列。</p>
      <div className="tabs">
        {(["tts", "voice_convert"] as const).map((workflow) => (
          <button
            key={workflow}
            type="button"
            aria-pressed={draft.workflow === workflow}
            disabled={disabled || uploading}
            onClick={() =>
              patch({
                workflow,
                model:
                  (
                    models.find((item) => item.workflow === workflow && item.available) ??
                    models.find((item) => item.workflow === workflow)
                  )?.id ?? "",
                voice: "",
              })
            }
          >
            {workflow === "tts" ? "文字生成语音" : "声音转换"}
          </button>
        ))}
      </div>
      {loading ? (
        <output>正在加载语音模型…</output>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid || disabled || uploading || transcribing) return;
            void onSubmit({
              workflow: draft.workflow,
              prompt: draft.workflow === "tts" ? draft.text.trim() : "",
              aspect: "portrait",
              seed: null,
              fast: false,
              target_id: draft.workflow === "voice_convert" ? (draft.source?.id ?? null) : null,
              reference_id: caps?.reference_audio ? (draft.reference?.id ?? null) : null,
              audio_model: draft.model,
              language: caps?.languages?.length ? draft.language : "Chinese",
              voice: caps?.voices?.length ? draft.voice : "",
              instruct: caps?.instruct || caps?.voice_design ? draft.instruct.trim() : "",
              reference_text:
                caps?.reference_text && draft.reference ? draft.referenceText.trim() : "",
              ...(caps?.conversion_modes?.length ? { conversion_mode: draft.mode } : {}),
            });
          }}
        >
          <label htmlFor="audio-model">语音模型</label>
          <select
            id="audio-model"
            value={draft.model}
            disabled={disabled || uploading}
            onChange={(e) => {
              const selected = models.find((m) => m.id === e.target.value);
              patch({
                model: e.target.value,
                voice: selected?.capabilities.voices?.[0] ?? "",
                language: selected?.capabilities.languages?.[0] ?? "Chinese",
                mode: selected?.capabilities.conversion_modes?.[0] ?? "",
              });
            }}
          >
            {models
              .filter((item) => item.workflow === draft.workflow)
              .map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                  {item.available ? "" : " · 未就绪"}
                </option>
              ))}
          </select>
          {model && !model.available && (
            <p className="hint">{model.reason || "模型尚未就绪，暂不能提交。"}</p>
          )}
          {draft.workflow === "tts" && (
            <>
              <label htmlFor="audio-text">台词</label>
              <textarea
                id="audio-text"
                rows={5}
                required
                value={draft.text}
                onChange={(e) => patch({ text: e.target.value })}
                placeholder="输入中文或英文台词…"
              />
            </>
          )}
          {caps?.languages?.length ? (
            <>
              <label htmlFor="audio-language">语言</label>
              <select
                id="audio-language"
                value={draft.language}
                onChange={(e) => patch({ language: e.target.value })}
              >
                {caps.languages.map((value) => (
                  <option key={value}>{value}</option>
                ))}
              </select>
            </>
          ) : null}
          {caps?.voices?.length ? (
            <>
              <label htmlFor="audio-voice">预设音色</label>
              <select
                id="audio-voice"
                value={draft.voice}
                onChange={(e) => patch({ voice: e.target.value })}
              >
                <option value="">请选择音色</option>
                {caps.voices.map((value) => (
                  <option key={value}>{value}</option>
                ))}
              </select>
            </>
          ) : null}
          {(caps?.voice_design || caps?.instruct) && (
            <>
              <label htmlFor="audio-instruct">
                {caps.voice_design ? "声音描述" : "表达指令（可选）"}
              </label>
              <textarea
                id="audio-instruct"
                rows={3}
                required={caps.voice_design && !draft.reference}
                value={draft.instruct}
                onChange={(e) => patch({ instruct: e.target.value })}
                placeholder={
                  caps.voice_design
                    ? "例如：成年女性，低沉柔和，语速舒缓"
                    : "例如：轻声关心，句尾稍作停顿"
                }
              />
            </>
          )}
          {(caps?.voice_design || caps?.instruct) && (
            <PromptOptimizer
              id="audio-instruct"
              label="声音指令"
              value={draft.instruct}
              onChange={(instruct) => patch({ instruct })}
              task={draft.reference ? "voice_expression" : "voice_design"}
              model={draft.model}
              csrf={csrf}
              disabled={disabled || uploading}
              parameters={{
                voice_mode: draft.reference ? "reference" : "description",
                language: draft.language,
              }}
              contextKey={draft.reference?.id}
            />
          )}
          <div className="uploads">
            {draft.workflow === "voice_convert" && input("source", "原录音")}
            {caps?.reference_audio &&
              input(
                "reference",
                caps.reference_audio_optional ? "目标参考音（可选）" : "目标参考音",
              )}
          </div>
          {caps?.reference_text && (!caps.reference_audio_optional || draft.reference) && (
            <>
              <label htmlFor="audio-reference-text">参考音文字（自动识别，可选校正）</label>
              <p className="hint">选择参考音后自动识别，无需手填；也可根据试听结果校正。</p>
              <textarea
                id="audio-reference-text"
                value={draft.referenceText}
                onChange={(e) => patch({ referenceText: e.target.value })}
              />
            </>
          )}
          {draft.workflow === "tts" &&
            transcript?.error &&
            transcript.id === draft.reference?.id && (
              <div role="alert">
                <p>参考音识别失败：{transcript.error}</p>
                <button type="button" onClick={() => setTranscriptRetry((value) => value + 1)}>
                  重试识别
                </button>
                <p className="hint">也可直接生成，后台会再次尝试识别。</p>
              </div>
            )}
          {caps?.conversion_modes?.length ? (
            <>
              <label htmlFor="audio-mode">转换方式</label>
              <select
                id="audio-mode"
                value={draft.mode}
                onChange={(e) => patch({ mode: e.target.value })}
              >
                {caps.conversion_modes.map((value) => (
                  <option key={value} value={value}>
                    {value === "preserve"
                      ? "保留原表演，只换音色"
                      : value === "style"
                        ? "同时迁移目标说话风格"
                        : value}
                  </option>
                ))}
              </select>
            </>
          ) : null}
          <p className="hint">
            录音支持 WAV / MP3 / FLAC，时长与格式由服务器检查。输出为 AI 语音实验产物。
          </p>
          {uploading && (
            <div>
              <output>
                {uploadKind === "source" ? "上传原录音" : "上传目标参考音"}：
                {uploadProgress === null
                  ? "正在连接…"
                  : uploadProgress < 100
                    ? `${uploadProgress}%`
                    : "100%，服务器正在校验音频…"}
              </output>
              {uploadKind === "source" && (
                <p className="hint">弱网可继续等待；上传完成后还需检查格式和时长。</p>
              )}
              <button type="button" onClick={() => controller.current?.abort()}>
                取消上传
              </button>
            </div>
          )}
          <button
            className="primary generate"
            type="submit"
            disabled={disabled || uploading || transcribing || !valid}
            aria-describedby={validationHint ? "audio-validation-hint" : undefined}
          >
            {uploading
              ? "正在上传…"
              : transcribing
                ? "正在识别参考音…"
                : draft.workflow === "tts"
                  ? "生成语音"
                  : "开始声音转换"}
          </button>
          {validationHint && (
            <output className="hint" id="audio-validation-hint">
              {validationHint}
            </output>
          )}
        </form>
      )}
      {error && (
        <div role="alert">
          <p>{error}</p>
          <button type="button" onClick={() => setRetry((old) => old + 1)}>
            重新加载模型
          </button>
        </div>
      )}
      {makingReference && (
        <AudioReferenceMaker
          csrf={csrf}
          onClose={() => setMakingReference(false)}
          onSelect={(file) => {
            patch({ reference: file });
            onChanged();
            setMakingReference(false);
          }}
        />
      )}
      {picker && (
        <Assets
          csrf={csrf}
          selectionType="audio"
          revision={revision}
          onClose={() => setPicker(null)}
          onSelect={(file) => {
            patch({ [picker]: file });
            setPicker(null);
          }}
        />
      )}
    </section>
  );
}
