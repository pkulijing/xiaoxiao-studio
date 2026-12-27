import { useEffect, useRef, useState } from "react";
import { Assets } from "./Assets";
import { AudioInput } from "./AudioInput";
import { type AudioModel, type ImageFile, isAudio, request } from "./api";
import { uploadAudioSource } from "./audioSourceUpload";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { PromptOptimizer } from "./PromptOptimizer";
import { type JobPayload, readStored } from "./storage";
import { UploadStatus } from "./UploadStatus";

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
  const [uploadProgress, setUploadProgress] = useState<UploadProgress>(initialUploadProgress);
  const [uploadKind, setUploadKind] = useState<"source" | "reference">("source");
  const [transcriptRetry, setTranscriptRetry] = useState(0);
  const [transcript, setTranscript] = useState<{
    id: string;
    loading: boolean;
    error: string;
  } | null>(null);
  const [picker, setPicker] = useState<"source" | "reference" | null>(null);
  const controller = useRef<AbortController | null>(null);
  const alive = useRef(false);
  const locked = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      controller.current?.abort();
      controller.current = null;
      locked.current = false;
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
  const blockingTranscript = transcribing && !caps?.reference_text_optional;
  const sourceError = draft.workflow === "voice_convert" ? roleError(draft.source, "source") : "";
  const referenceError = caps?.reference_audio ? roleError(draft.reference, "reference") : "";
  const valid = Boolean(
    model?.available &&
      !sourceError &&
      !referenceError &&
      (draft.workflow === "tts"
        ? draft.text.trim() && draft.text.length <= (caps?.max_text ?? 8000)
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
  let validationHint = blockingTranscript
    ? "正在识别参考音，完成后即可生成，无需手填文字。"
    : transcribing
      ? "正在后台识别参考音；可直接提交（可控克隆），或等待识别完成后走高保真克隆。"
      : "";
  if (!valid && model?.available) {
    if (sourceError || referenceError) {
      validationHint = sourceError || referenceError;
    } else if (draft.workflow === "tts" && !draft.text.trim()) {
      validationHint = "请填写要朗读的台词。";
    } else if (draft.workflow === "tts" && draft.text.length > (caps?.max_text ?? 8000)) {
      validationHint = `当前模型台词最多 ${caps?.max_text ?? 8000} 字符，请缩短台词。`;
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
    if (
      !(kind === "source" ? /\.(wav|mp3|flac|webm|m4a|ogg)$/i : /\.(wav|mp3|flac)$/i).test(
        file.name,
      )
    ) {
      setError(
        kind === "source"
          ? "请上传 WAV、MP3、FLAC、WebM、M4A 或 OGG 音频。"
          : "请上传 WAV、MP3 或 FLAC 音频。",
      );
      return;
    }
    const maxMiB = kind === "source" ? 200 : 20;
    if (file.size > maxMiB * 1024 * 1024) {
      setError(`${kind === "source" ? "原录音" : "目标参考音"}不能超过 ${maxMiB} MiB。`);
      return;
    }
    locked.current = true;
    setUploadKind(kind);
    setUploadProgress(initialUploadProgress);
    setUploading(true);
    setError("");
    const abort = new AbortController();
    controller.current = abort;
    try {
      const body = new FormData();
      body.append("file", file);
      const result =
        kind === "source"
          ? await uploadAudioSource(file, csrf, abort.signal, (percent) => {
              if (alive.current && controller.current === abort) setUploadProgress(percent);
            })
          : await uploadMedia("/files", body, csrf, abort.signal, (progress) => {
              if (alive.current && controller.current === abort) setUploadProgress(progress);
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
      if (controller.current === abort) {
        controller.current = null;
        locked.current = false;
        if (alive.current) setUploading(false);
      }
    }
  }
  const input = (kind: "source" | "reference", label: string) => (
    <AudioInput
      id={`audio-${kind}`}
      label={label}
      value={draft[kind]}
      csrf={csrf}
      purpose={kind}
      disabled={disabled || uploading}
      description={
        kind === "source"
          ? "原录音：最长 10 分钟，最大 200 MiB。"
          : "目标参考音：最长 90 秒，最大 20 MiB，推荐 5–30 秒。"
      }
      onUpload={(file) => void upload(file, kind)}
      onPick={() => setPicker(kind)}
      onClear={() => patch({ [kind]: null })}
      onSelect={(file) => {
        patch({ [kind]: file });
        onChanged();
      }}
    />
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
            onClick={() => {
              const selected =
                models.find((item) => item.workflow === workflow && item.available) ??
                models.find((item) => item.workflow === workflow);
              patch({
                workflow,
                model: selected?.id ?? "",
                voice: selected?.capabilities.voices?.[0] ?? "",
                language: selected?.capabilities.languages?.[0] ?? "Chinese",
                mode: selected?.capabilities.conversion_modes?.[0] ?? "",
              });
            }}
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
            if (!valid || disabled || uploading || blockingTranscript) return;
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
                maxLength={caps?.max_text ?? 8000}
                required
                value={draft.text}
                onChange={(e) => patch({ text: e.target.value })}
                placeholder={
                  draft.model === "morpheus"
                    ? "输入英文台词，可使用 <laugh>、<chuckle>、<sigh>…"
                    : draft.model === "voxcpm2"
                      ? "输入中文、方言或 30 种多语种台词…"
                      : "输入中文或英文台词…"
                }
              />
              <p className="hint">
                {draft.model === "morpheus"
                  ? "英语 · baddy 音色 · 最多 1000 字符。情绪标签直接写在台词中；长台词分段生成，接缝处语气可能变化。"
                  : "台词最多 8000 字符，总音频最长 60 分钟；实际时长由台词和语速决定。"}
              </p>
              {draft.model === "voxcpm2" && (
                <p className="hint">
                  原生 48 kHz 输出，自动识别 30 种语言与 9
                  种中文方言（四川话、粤语、吴语、东北话、河南话、陕西话、山东话、天津话、闽南话）；上传参考音时配合声音描述走可控克隆，不写声音描述并保留参考文字则走高保真克隆。
                </p>
              )}
              {draft.model === "breeze2" && (
                <p className="hint">
                  长台词优先按句号、其次按逗号等停顿自动分段，约 30
                  秒一段，完成后合并为一个音频。超长语音会复用固定音色重建续读会话，接缝处语气可能略有变化。
                </p>
              )}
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
                  draft.model === "voxcpm2"
                    ? "例如：四川话，热情爽朗的大叔；配合参考音时可写情绪指令：语气轻快兴奋"
                    : caps.voice_design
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
              <label htmlFor="audio-reference-text">
                {caps.reference_text_optional
                  ? "参考音文字（可选，自动识别）"
                  : "参考音文字（自动识别，可选校正）"}
              </label>
              <p className="hint">
                {caps.reference_text_optional
                  ? "可不填文字直接提交可控/基础克隆；保留参考文字且不填声音描述时走高保真克隆。"
                  : "选择参考音后自动识别，无需手填；也可根据试听结果校正。"}
              </p>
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
            支持上传或现场录音，时长与格式由服务器检查。输出为 AI 语音实验产物。
          </p>
          {uploading && (
            <div>
              <UploadStatus
                progress={uploadProgress}
                label={uploadKind === "source" ? "原录音" : "目标参考音"}
              />
              <button type="button" onClick={() => controller.current?.abort()}>
                取消上传
              </button>
            </div>
          )}
          <button
            className="primary generate"
            type="submit"
            disabled={disabled || uploading || blockingTranscript || !valid}
            aria-describedby={validationHint ? "audio-validation-hint" : undefined}
          >
            {uploading
              ? "正在上传…"
              : blockingTranscript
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
