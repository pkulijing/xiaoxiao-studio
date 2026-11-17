import { type ReactNode, useEffect, useRef, useState } from "react";
import { type ImageFile, type Job, request } from "./api";
import { ChatVoiceReference } from "./ChatVoiceReference";
import { createJobId } from "./id";
import { LiveAvatarPlayer } from "./LiveAvatar";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { PromptOptimizer } from "./PromptOptimizer";
import { type JobPayload, readStored } from "./storage";
import { UploadStatus } from "./UploadStatus";

const phases: Record<string, string> = {
  preparing: "准备会话",
  loading_video: "加载人物模型",
  loading_voice: "加载声音模型",
  warming: "预热中，准备完成后可多轮聊天",
  ready: "可以提问",
  replying: "正在回答",
  interrupting: "已停止播放，正在丢弃旧回答",
  ending: "正在结束会话",
  ended: "对话已结束",
  interrupted: "对话已中断",
  failed: "对话失败",
  transcribing_reference: "识别声音参考文字",
  preparing_reference: "准备声音参考",
};

export function ChatComposer({
  image,
  imageInput,
  disabled,
  onSubmit,
  csrf = null,
}: {
  image: ImageFile | null;
  imageInput: ReactNode;
  disabled: boolean;
  onSubmit: (payload: Omit<JobPayload, "id">) => Promise<void>;
  csrf?: string | null;
}) {
  type Draft = {
    mode: "reference" | "description";
    instruct: string;
    referenceInstruct: string;
    persona: string;
    reference: ImageFile | null;
    referenceText: string;
  };
  const [draft, setDraft] = useState<Draft>(() => ({
    mode: "description",
    instruct: "温柔清晰的成年女性，普通话，自然聊天语气。",
    referenceInstruct: "",
    persona:
      "你是一位友善、自然的聊天伙伴。认真回应我的想法和感受，不知道时直接说明，不编造我的经历。",
    reference: null,
    referenceText: "",
    ...readStored<Draft>("chat-persona-draft"),
  }));
  useEffect(() => {
    try {
      localStorage.setItem("chat-persona-draft", JSON.stringify(draft));
    } catch {
      /* 不影响本次配置 */
    }
  }, [draft]);
  const patch = (value: Partial<Draft>) => setDraft((old) => ({ ...old, ...value }));
  const referenceOK =
    draft.reference &&
    !draft.reference.deleted &&
    draft.reference.media_type?.startsWith("audio/") &&
    typeof draft.reference.duration === "number" &&
    draft.reference.duration >= 0.3 &&
    draft.reference.duration <= 30 &&
    draft.referenceText.trim();
  const instruct = draft.mode === "reference" ? draft.referenceInstruct : draft.instruct;
  return (
    <section aria-label="数字人对话设置">
      {imageInput}
      <label htmlFor="chat-persona">人物设定 Prompt</label>
      <textarea
        id="chat-persona"
        value={draft.persona}
        maxLength={4000}
        disabled={disabled}
        onChange={(event) => patch({ persona: event.target.value })}
        placeholder="例如：你叫林夏，是我的朋友，喜欢旅行，说话随和；先回应感受，不编造我的经历。"
      />
      <p className="hint">
        设定身份、背景、性格、关系和说话方式。每轮回复依据这份设定、当前问题及字符预算内的已完成对话；默认保留10000字符，超限按整轮收缩。没有自动联网搜索。会话创建后固定，修改设置在新会话生效。
      </p>
      <PromptOptimizer
        id="chat-persona"
        label="人物设定"
        value={draft.persona}
        onChange={(persona) => patch({ persona })}
        task="persona"
        model="llm"
        csrf={csrf}
        disabled={disabled}
      />
      <label htmlFor="chat-voice-mode">声音来源</label>
      <select
        id="chat-voice-mode"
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
      <label htmlFor="chat-instruct">
        {draft.mode === "reference" ? "声音表达补充（可选）" : "聊天音色描述"}
      </label>
      <textarea
        id="chat-instruct"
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
      <p className="hint">
        先准备一次人物和声音，再在下方会话中连续聊天。支持文字、短句录音和手动打断；空闲10分钟自动释放显卡。
      </p>
      <PromptOptimizer
        id="chat-instruct"
        label="聊天声音指令"
        value={instruct}
        onChange={(value) =>
          patch(draft.mode === "reference" ? { referenceInstruct: value } : { instruct: value })
        }
        task={draft.mode === "reference" ? "voice_expression" : "voice_design"}
        model="breeze2"
        csrf={csrf}
        disabled={disabled}
        parameters={{ voice_mode: draft.mode }}
        contextKey={draft.reference?.id}
      />
      <p className="hint">
        人物设定、问题文字和聊天上下文会发送至已配置的
        DeepSeek；人物图片、声音参考及其转写留在本地。回复采用短句以控制等待。
      </p>
      <button
        type="button"
        disabled={
          disabled ||
          !image ||
          image.deleted ||
          !draft.persona.trim() ||
          (draft.mode === "reference" ? !referenceOK : !instruct.trim())
        }
        onClick={() =>
          void onSubmit({
            workflow: "avatar_chat",
            prompt: "数字人对话",
            instruct,
            persona: draft.persona,
            voice_mode: draft.mode,
            target_id: image?.id ?? null,
            reference_id: draft.mode === "reference" ? (draft.reference?.id ?? null) : null,
            reference_text: draft.mode === "reference" ? draft.referenceText : "",
            aspect: "square",
            seed: null,
            fast: true,
          })
        }
      >
        准备数字人对话
      </button>
    </section>
  );
}

export function ChatPanel({ job: initial, csrf }: { job: Job; csrf: string | null }) {
  const [job, setJob] = useState(initial);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [recording, setRecording] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [pending, setPending] = useState<{ id: string; text: string } | null>(null);
  const [ending, setEnding] = useState(false);
  const [replay, setReplay] = useState<string | null>(null);
  const alive = useRef(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const capture = useRef<MediaStream | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const control = useRef<AbortController | null>(null);
  const captureVersion = useRef(0);
  const uploadControl = useRef<AbortController | null>(null);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress | null>(null);
  const turn = job.chat_turns?.at(-1);
  const playingTurn = replay ? job.chat_turns?.find((item) => item.id === replay) : turn;
  const active = ["running", "queued", "submitting"].includes(job.status);
  const ready = active && job.chat_phase === "ready" && !ending;
  const unavailable = !globalThis.isSecureContext
    ? "麦克风需要 HTTPS 或本机 localhost；这里可输入文字或上传短录音。"
    : !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined"
      ? "当前浏览器不支持录音，可输入文字或上传短录音。"
      : "";

  function accept(updated: Job) {
    setJob((previous) =>
      (updated.chat_revision ?? 0) >= (previous.chat_revision ?? 0) ? updated : previous,
    );
  }

  useEffect(() => {
    alive.current = true;
    const abort = new AbortController();
    control.current = abort;
    let pollTimer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const updated = await request<Job>(`/jobs/${initial.id}`, null, { signal: abort.signal });
        if (abort.signal.aborted) return;
        setJob((previous) =>
          (updated.chat_revision ?? 0) >= (previous.chat_revision ?? 0) ? updated : previous,
        );
        if (["running", "queued", "submitting"].includes(updated.status))
          pollTimer = setTimeout(() => void poll(), 350);
      } catch (reason) {
        if (!abort.signal.aborted) {
          setError(reason instanceof Error ? reason.message : "读取会话失败");
          pollTimer = setTimeout(() => void poll(), 1500);
        }
      }
    };
    void poll();
    return () => {
      alive.current = false;
      captureVersion.current += 1;
      abort.abort();
      uploadControl.current?.abort();
      uploadControl.current = null;
      clearTimeout(pollTimer);
      if (timer.current) clearTimeout(timer.current);
      const current = recorder.current;
      if (current) {
        current.onstop = null;
        current.ondataavailable = null;
        if (current.state !== "inactive") current.stop();
      }
      for (const track of capture.current?.getTracks() ?? []) track.stop();
    };
  }, [initial.id]);

  useEffect(() => {
    if (active) return;
    uploadControl.current?.abort();
    captureVersion.current += 1;
    if (timer.current) clearTimeout(timer.current);
    if (recorder.current) {
      recorder.current.onstop = null;
      if (recorder.current.state !== "inactive") recorder.current.stop();
    }
    for (const track of capture.current?.getTracks() ?? []) track.stop();
    setRecording(false);
    setRequesting(false);
  }, [active]);

  async function action(path: string, body: unknown) {
    const updated = await request<Job>(`/avatar-chats/${job.id}/${path}`, csrf, {
      method: "POST",
      body: JSON.stringify(body),
      signal: control.current?.signal,
    });
    if (alive.current) accept(updated);
  }

  async function send() {
    if (busy || !ready || (!pending && !text.trim())) return;
    const payload = pending ?? { id: createJobId(), text: text.trim() };
    setPending(payload);
    setBusy(true);
    setError("");
    try {
      await action("turns", payload);
      if (alive.current) {
        setText("");
        setPending(null);
        setDismissed(null);
        setReplay(null);
      }
    } catch (reason) {
      if (alive.current)
        setError(reason instanceof Error ? reason.message : "发送失败，请重试同一轮次");
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function interrupt() {
    if (!turn) return;
    setDismissed(turn.id);
    setError("");
    try {
      await action("interrupt", { id: turn.id });
    } catch (reason) {
      if (alive.current) setError(reason instanceof Error ? reason.message : "打断请求失败");
    }
  }

  async function transcribe(file: File) {
    if (busy || uploadControl.current || !ready) return;
    const abort = new AbortController();
    uploadControl.current = abort;
    setUploadProgress(initialUploadProgress);
    setBusy(true);
    setError("");
    try {
      if (file.size > 10 * 1024 * 1024) throw new Error("请使用10 MiB以内的短录音");
      const form = new FormData();
      form.append("file", file);
      const source = await uploadMedia("/audio/source", form, csrf, abort.signal, (progress) => {
        if (alive.current && uploadControl.current === abort) setUploadProgress(progress);
      });
      if (abort.signal.aborted || uploadControl.current !== abort) return;
      if (!source.duration || source.duration > 20) throw new Error("请使用0.3～20秒的短录音");
      const result = await request<{ text: string }>(`/files/${source.id}/transcript`, csrf, {
        method: "POST",
        signal: abort.signal,
      });
      if (result.text.length > 500) throw new Error("识别文字超过500字，请缩短录音");
      if (alive.current && uploadControl.current === abort && !abort.signal.aborted)
        setText(result.text);
    } catch (reason) {
      if (alive.current && uploadControl.current === abort)
        setError(
          abort.signal.aborted
            ? "上传已取消，可以重新选择录音。"
            : reason instanceof Error
              ? reason.message
              : "识别失败",
        );
    } finally {
      if (uploadControl.current === abort) {
        uploadControl.current = null;
        if (alive.current) {
          setBusy(false);
          setUploadProgress(null);
        }
      }
    }
  }

  async function record() {
    if (!ready || busy || requesting || recording || unavailable) return;
    setRequesting(true);
    setError("");
    const version = ++captureVersion.current;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!alive.current || captureVersion.current !== version) {
        for (const track of stream.getTracks()) track.stop();
        return;
      }
      capture.current = stream;
      const mime = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find((value) =>
        MediaRecorder.isTypeSupported(value),
      );
      const current = mime
        ? new MediaRecorder(stream, { mimeType: mime })
        : new MediaRecorder(stream);
      recorder.current = current;
      const chunks: Blob[] = [];
      current.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      current.onstop = () => {
        if (timer.current) clearTimeout(timer.current);
        for (const track of stream.getTracks()) track.stop();
        if (!alive.current) return;
        setRecording(false);
        const type = current.mimeType || "audio/webm";
        const extension = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
        void transcribe(new File(chunks, `chat-recording.${extension}`, { type }));
      };
      current.start();
      setRecording(true);
      timer.current = setTimeout(() => {
        if (current.state !== "inactive") current.stop();
      }, 20_000);
    } catch (reason) {
      for (const track of capture.current?.getTracks() ?? []) track.stop();
      if (alive.current) setError(reason instanceof Error ? reason.message : "无法使用麦克风");
    } finally {
      if (alive.current) setRequesting(false);
    }
  }

  return (
    <section aria-label="数字人聊天会话" className="chat-session">
      <p>
        <strong>{phases[job.chat_phase ?? ""] ?? "数字人对话"}</strong>
        {job.prepare_seconds != null && ` · 本次准备 ${job.prepare_seconds.toFixed(1)} 秒`}
      </p>
      <details>
        <summary>本次人物与声音设定</summary>
        <p style={{ whiteSpace: "pre-wrap" }}>
          {job.persona ?? "通用聊天（历史会话未配置人物设定）"}
        </p>
        <p>声音来源：{job.voice_mode === "reference" ? "参考音频克隆" : "文字设计音色"}</p>
        {job.voice_mode === "reference" ? (
          <>
            <p>
              参考素材：
              {job.inputs.find((file) => file.id === job.reference_id)?.name ?? "原参考素材"}
            </p>
            {job.inputs.some((file) => file.id === job.reference_id && !file.deleted) && (
              <a href={`/api/files/${job.reference_id}`} target="_blank" rel="noreferrer">
                试听本次声音参考
              </a>
            )}
            <p>参考文字：{job.reference_text}</p>
            {job.instruct && <p>声音表达补充：{job.instruct}</p>}
          </>
        ) : (
          <p>{job.instruct ?? "历史音色描述"}</p>
        )}
      </details>
      {active && (
        <button
          type="button"
          disabled={ending}
          onClick={() => {
            setEnding(true);
            captureVersion.current += 1;
            if (timer.current) clearTimeout(timer.current);
            setRequesting(false);
            setDismissed(turn?.id ?? null);
            if (recorder.current) recorder.current.onstop = null;
            if (recorder.current?.state !== "inactive") recorder.current?.stop();
            for (const track of capture.current?.getTracks() ?? []) track.stop();
            setRecording(false);
            void action("end", {}).catch((reason) => {
              if (alive.current) {
                setError(reason.message);
                setEnding(false);
              }
            });
          }}
        >
          结束会话并释放显卡
        </button>
      )}
      <section className="chat-transcript" aria-label="聊天记录">
        <LlmUsageDetails turns={job.chat_turns} />
        {job.chat_turns?.map((item, index) => (
          <div key={item.id} className="chat-turn">
            <p>
              <strong>我：</strong>
              {item.user}
            </p>
            <p>
              <strong>数字人：</strong>
              {item.reply || "正在准备回答…"}
            </p>
            {item.status === "interrupted" && (
              <p className="hint">此回答已打断，不加入下一轮上下文。</p>
            )}
            {item.error && <output>{item.error}</output>}
            {item.first_chunk_seconds != null && (
              <p className="hint">
                本轮首片生成 {item.first_chunk_seconds.toFixed(2)} 秒（不含浏览器播放等待）
              </p>
            )}
            {item.chunks.length > 0 && (
              <button
                type="button"
                disabled={turn?.status === "running"}
                aria-label={`回看第${index + 1}轮回答`}
                onClick={() => {
                  setReplay(item.id);
                  setDismissed(null);
                }}
              >
                回看回答
              </button>
            )}
            {item.chunks.length > 0 && (
              <details>
                <summary>回答片段下载</summary>
                {item.chunks
                  .filter((chunk) =>
                    job.outputs.some((file) => file.id === chunk.file_id && !file.deleted),
                  )
                  .map((chunk) => (
                    <p key={chunk.file_id}>
                      <span className="hint">
                        {
                          (
                            initial.outputs.find(
                              (file) => file.id === chunk.file_id && !file.name_pending,
                            ) ?? job.outputs.find((file) => file.id === chunk.file_id)
                          )?.name
                        }
                      </span>{" "}
                      <a href={`/api/files/${chunk.file_id}?download=true`}>
                        下载片段 {chunk.index + 1}
                      </a>
                    </p>
                  ))}
              </details>
            )}
          </div>
        ))}
      </section>
      {playingTurn &&
        playingTurn.id !== dismissed &&
        (playingTurn.status !== "interrupted" || replay === playingTurn.id) && (
          <LiveAvatarPlayer
            key={`${playingTurn.id}-${replay === playingTurn.id ? "replay" : "live"}`}
            job={{
              ...job,
              live_chunks: playingTurn.chunks,
              seconds: playingTurn.chunks.reduce((sum, chunk) => sum + chunk.seconds, 0),
              live_phase: playingTurn.status === "running" ? "generating" : "completed",
              status: playingTurn.status === "running" ? "running" : "completed",
              spoken_text: undefined,
            }}
            disabled={false}
            onStop={() => void interrupt()}
            initialBuffer={0.9}
            autoStart={playingTurn.status === "running" || replay === playingTurn.id}
            chat
          />
        )}
      {turn?.status === "running" && (
        <button type="button" onClick={() => void interrupt()}>
          打断当前回答
        </button>
      )}
      {active && (
        <>
          <label htmlFor={`chat-text-${job.id}`}>输入问题或修正识别文字</label>
          <textarea
            id={`chat-text-${job.id}`}
            value={text}
            maxLength={500}
            disabled={busy || recording || Boolean(pending)}
            onChange={(event) => setText(event.target.value)}
          />
          <button
            type="button"
            disabled={!ready || busy || recording || (!text.trim() && !pending)}
            onClick={() => void send()}
          >
            {pending ? "重试同一问题" : "发送问题"}
          </button>
          {pending && (
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setPending(null);
                setText("");
              }}
            >
              放弃重试
            </button>
          )}
          <button
            type="button"
            disabled={!ready || busy || requesting || Boolean(unavailable)}
            onClick={() => (recording ? recorder.current?.stop() : void record())}
          >
            {recording ? "结束录音并识别" : requesting ? "等待麦克风权限" : "开始短句录音"}
          </button>
          {recording && <output>正在录音，最长20秒；结束后可修正文字再发送。</output>}
          {unavailable && <p className="hint">{unavailable}</p>}
          <label htmlFor={`chat-audio-${job.id}`}>上传短录音（最多20秒）</label>
          <input
            id={`chat-audio-${job.id}`}
            type="file"
            accept="audio/*"
            disabled={!ready || busy || recording}
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void transcribe(file);
            }}
          />
          {uploadProgress && (
            <>
              <UploadStatus progress={uploadProgress} label="短录音" />
              <button type="button" onClick={() => uploadControl.current?.abort()}>
                取消上传
              </button>
            </>
          )}
          {busy && !uploadProgress && <output>正在提交或识别…</output>}
        </>
      )}
      {(error || job.error) && <p role="alert">{error || job.error}</p>}
    </section>
  );
}

import { LlmUsageDetails } from "./LlmUsage";
