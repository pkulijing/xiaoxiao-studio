import { useEffect, useRef, useState } from "react";
import { AudioPlayer } from "./AudioPlayer";
import { ApiError, type ImageFile, isAudio, type Job, request, submissionOrigin } from "./api";
import { type AudioFormat, readAudioFormat } from "./audioFormat";
import { ChatVoiceReference } from "./ChatVoiceReference";
import { createJobId } from "./id";
import { LlmUsageDetails } from "./LlmUsage";
import { PromptOptimizer } from "./PromptOptimizer";
import { readStored } from "./storage";
import { VoiceDiagnostics } from "./VoiceDiagnostics";
import { CharacterImage, VoiceImages } from "./VoiceImages";
import { VoiceCapture } from "./voiceCapture";
import { type VoiceAudioPacket, VoicePlayback } from "./voicePlayback";
import { type UploadState, VoiceUpload } from "./voiceUpload";

const phaseNames: Record<string, string> = {
  connecting: "连接中",
  microphone: "等待麦克风权限",
  preparing: "准备声音与识别模型",
  loading_voice: "加载声音模型",
  loading_asr: "加载语音识别模型",
  warming: "预热声音模型",
  preparing_reference: "准备声音参考",
  transcribing_reference: "识别参考音文字",
  ready: "正在听，你可以直接说话",
  listening: "正在听你说话",
  transcribing: "正在识别",
  thinking: "正在思考",
  replying: "正在回答，你随时可以开口打断",
  ended: "通话已结束",
  disconnected: "连接已断开，可继续原对话",
  paused: "对话已暂停，可以继续",
  reconnecting: "网络连接中断，录音正在本地暂存，正在重连",
};
type Draft = {
  conversationMode: "dialogue" | "ramble";
  topic: string;
  persona: string;
  mode: "reference" | "description";
  instruct: string;
  referenceInstruct: string;
  reference: ImageFile | null;
  referenceText: string;
  imageAgent: boolean;
  avatar: ImageFile | null;
};
type Turn = {
  id: string;
  user: string;
  reply: string;
  status: string;
  voice_instruction?: string;
  automatic?: boolean;
};
type Runtime = {
  ramble: boolean;
  rambleReady: boolean;
  rambleControl: number;
  ramblePending: boolean;
  ramblePaused: boolean;
  capture: VoiceCapture;
  upload: VoiceUpload;
  player: VoicePlayback;
  socket: WebSocket | null;
  turn: string | null;
  ready: boolean;
  closed: boolean;
  generating: boolean;
  connectTimer: ReturnType<typeof setTimeout> | null;
  retryTimer: ReturnType<typeof setTimeout> | null;
  inputPaused: boolean;
  userMuted: boolean;
  hasJob: boolean;
  revision: number;
  jobId: string;
};

function withDiagnosticErrors(job: Job, errors?: Map<string, string>): Job {
  if (!errors?.size) return job;
  return {
    ...job,
    chat_turns: job.chat_turns?.map((turn) => ({
      ...turn,
      llm_diagnostic_error: errors.get(turn.id) ?? turn.llm_diagnostic_error,
    })),
  };
}

function dispose(runtime: Runtime, end = false) {
  if (runtime.closed) return;
  if (runtime.ready && !runtime.ramble) {
    runtime.capture.flush();
    runtime.upload.boundary();
  }
  runtime.closed = true;
  runtime.ready = false;
  if (runtime.retryTimer) clearTimeout(runtime.retryTimer);
  if (runtime.connectTimer) clearTimeout(runtime.connectTimer);
  runtime.upload.close();
  runtime.capture.close();
  runtime.player.close();
  if (runtime.socket) {
    const socket = runtime.socket;
    socket.onmessage = socket.onopen = socket.onclose = socket.onerror = null;
    if (socket.readyState === 1) socket.send(JSON.stringify({ type: end ? "end" : "detach" }));
    socket.close();
  }
}

export function VoiceCall({
  audioFormat = readAudioFormat(),
  csrf,
  disabled,
  onJob,
  resumeJobId = null,
  realtimeAvailable = true,
}: {
  audioFormat?: AudioFormat;
  csrf: string | null;
  disabled: boolean;
  onJob: (job: Job) => void;
  resumeJobId?: string | null;
  realtimeAvailable?: boolean;
}) {
  const diagnosticErrors = useRef(new Map<string, Map<string, string>>());
  const [draft, setDraft] = useState<Draft>(() => ({
    conversationMode: "dialogue",
    topic: "",
    persona:
      "你是一位友善、自然的聊天伙伴。认真回应我的想法和感受，不知道时直接说明，不编造我的经历。",
    mode: "description",
    instruct: "温柔清晰的成年女性，普通话，自然聊天语气。",
    referenceInstruct: "",
    reference: null,
    referenceText: "",
    imageAgent: false,
    avatar: null,
    ...(readStored<Draft>("voice-call-draft") ?? readStored<Draft>("chat-persona-draft")),
  }));
  const [phase, setPhase] = useState("ended");
  const [active, setActive] = useState(false);
  const [muted, setMuted] = useState(false);
  const [ramblePaused, setRamblePaused] = useState(false);
  const [ramblePending, setRamblePending] = useState(false);
  const [error, setError] = useState("");
  const [inputNotice, setInputNotice] = useState("");
  const [uploadState, setUploadState] = useState<UploadState | null>(null);
  const [recognitionSeconds, setRecognitionSeconds] = useState(0);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState("");
  const [imageBusy, setImageBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [resumeId, setResumeId] = useState<string | null>(null);
  const [loadingRecovery, setLoadingRecovery] = useState(false);
  const [releasing, setReleasing] = useState(false);
  const releaseRequest = useRef<AbortController | null>(null);
  const recoveryRequest = useRef<AbortController | null>(null);
  const transcript = useRef<HTMLElement | null>(null);
  const runtime = useRef<Runtime | null>(null);
  const mounted = useRef(true);
  const latestOnJob = useRef(onJob);
  latestOnJob.current = onJob;
  useEffect(() => {
    const node = transcript.current;
    if (node && turns.length) node.scrollTop = node.scrollHeight;
  }, [turns]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      releaseRequest.current?.abort();
      recoveryRequest.current?.abort();
      if (runtime.current) dispose(runtime.current);
    };
  }, []);
  useEffect(() => {
    let id = resumeJobId;
    try {
      id ??= localStorage.getItem("voice-call-last-id");
    } catch {
      /* 仍可从历史选择。 */
    }
    if (!id) return;
    if (active || (runtime.current && !runtime.current.closed)) {
      if (resumeJobId && runtime.current && resumeJobId !== runtime.current.jobId)
        setError("请先挂断当前通话，再选择其他对话。");
      return;
    }
    const abort = new AbortController();
    recoveryRequest.current = abort;
    setLoadingRecovery(true);
    void request<Job>(`/jobs/${encodeURIComponent(id)}`, null, { signal: abort.signal })
      .then((saved) => {
        if (abort.signal.aborted) return;
        if (
          saved.workflow !== "voice_chat" ||
          saved.hidden ||
          ["deleted", "delete_failed"].includes(saved.status)
        )
          throw new Error("该对话已删除或不可恢复");
        setResumeId(saved.id);
        setJob(saved);
        setTurns(saved.chat_turns ?? []);
        setPhase("paused");
        latestOnJob.current(saved);
      })
      .catch((reason) => {
        if (abort.signal.aborted) return;
        if (reason instanceof ApiError && reason.status === 404) {
          try {
            localStorage.removeItem("voice-call-last-id");
          } catch {
            /* 不影响新建。 */
          }
          setResumeId(null);
        } else setError(reason instanceof Error ? reason.message : "原对话读取失败");
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoadingRecovery(false);
      });
    return () => abort.abort();
  }, [resumeJobId, active]);
  useEffect(() => {
    try {
      localStorage.setItem("voice-call-draft", JSON.stringify(draft));
    } catch {
      /* 草稿持久化失败不影响通话。 */
    }
  }, [draft]);
  const rambling = active
    ? (runtime.current?.ramble ?? draft.conversationMode === "ramble")
    : draft.conversationMode === "ramble";
  function unavailableFor(ramble: boolean) {
    if (!realtimeAvailable)
      return "当前为远程算力模式，实时语音通话将在下一阶段接入；历史对话与录音仍可查看和下载。";
    if (typeof AudioContext === "undefined" || typeof WebSocket === "undefined")
      return "当前浏览器不支持语音播放，请使用现代浏览器。";
    if (!ramble && !globalThis.isSecureContext)
      return "麦克风需要 HTTPS 或本机 localhost；请在安全地址打开语音通话。";
    if (!ramble && !navigator.mediaDevices?.getUserMedia)
      return "当前浏览器不支持语音通话，请使用支持麦克风的现代浏览器。";
    return "";
  }
  const unavailable = unavailableFor(draft.conversationMode === "ramble");
  const referenceOK =
    draft.reference &&
    !draft.reference.deleted &&
    isAudio(draft.reference) &&
    typeof draft.reference.duration === "number" &&
    draft.reference.duration >= 0.3 &&
    draft.reference.duration <= 30 &&
    draft.referenceText.trim();
  const instruct = draft.mode === "reference" ? draft.referenceInstruct : draft.instruct;
  const valid =
    !imageBusy &&
    draft.persona.trim() &&
    (draft.mode === "reference" ? referenceOK : instruct.trim()) &&
    (draft.conversationMode !== "ramble" || draft.topic.trim()) &&
    (draft.conversationMode === "ramble" ||
      !draft.imageAgent ||
      (draft.avatar && !draft.avatar.deleted && draft.avatar.media_type === "image/png"));
  function patch(value: Partial<Draft>) {
    setDraft((old) => ({ ...old, ...value }));
  }
  function fail(current: Runtime, message: string) {
    if (current.closed) return;
    dispose(current);
    if (mounted.current && runtime.current === current) {
      setActive(false);
      setMuted(false);
      setPhase("disconnected");
      setError(message);
    }
  }
  function hangup() {
    if (runtime.current) dispose(runtime.current, true);
    setActive(false);
    setMuted(false);
    setPhase("ended");
  }
  function editTurn(id: string, update: Partial<Turn>) {
    setTurns((previous) => {
      const exists = previous.some((turn) => turn.id === id);
      const next = exists
        ? previous
        : [...previous, { id, user: "", reply: "", status: "running" }];
      return next.map((turn) => (turn.id === id ? { ...turn, ...update } : turn));
    });
  }
  async function start(target?: string) {
    const ramble = (target ? job?.conversation_mode : draft.conversationMode) === "ramble";
    if (
      (runtime.current && !runtime.current.closed) ||
      disabled ||
      (!target && !valid) ||
      unavailableFor(ramble) ||
      releasing
    )
      return;
    recoveryRequest.current?.abort();
    setLoadingRecovery(false);
    const identifier = target ?? createJobId();
    setActive(true);
    setMuted(false);
    setError("");
    setInputNotice("");
    if (!target) {
      setTurns([]);
      setJob(null);
    }
    setRamblePaused(Boolean(target && job?.ramble_paused));
    setRamblePending(false);
    setPhase(ramble ? "connecting" : "microphone");
    let current: Runtime;
    const send = (message: unknown) => {
      if (!current.closed && current.socket?.readyState === 1)
        current.socket.send(JSON.stringify(message));
    };
    const player = new VoicePlayback(
      (turn_id, samples) => send({ type: "played", turn_id, samples }),
      undefined,
      () => {
        if (!current.closed && !current.generating && mounted.current) setPhase("ready");
      },
    );
    const upload = new VoiceUpload(
      () => current.socket,
      (state) => {
        if (current.closed || !mounted.current) return;
        setUploadState(state);
        if (current.inputPaused !== state.paused) {
          current.inputPaused = state.paused;
          current.capture.mute(state.paused || current.userMuted);
          if (state.paused) current.upload.boundary();
        }
      },
      () => {
        if (!current.closed && mounted.current)
          setError(
            "本地录音暂存失败，已暂停收音；未确认内容保留在当前页面，请勿关闭，可重试保存。",
          );
      },
      { job: identifier, stream: createJobId() },
    );
    const capture = new VoiceCapture((packet) => {
      if (current.closed || !current.ready) return;
      upload.push(packet, current.generating || player.playing ? 2 : 0);
    });
    current = {
      ramble,
      rambleReady: false,
      rambleControl: 0,
      ramblePending: false,
      ramblePaused: Boolean(target && job?.ramble_paused),
      capture,
      upload,
      player,
      socket: null,
      turn: null,
      ready: false,
      closed: false,
      generating: false,
      connectTimer: null,
      retryTimer: null,
      inputPaused: false,
      userMuted: false,
      hasJob: Boolean(target),
      revision: 0,
      jobId: identifier,
    };
    runtime.current = current;
    try {
      await upload.ready;
      if (current.closed) return;
      await player.unlock();
      if (current.closed) return;
      if (!ramble) {
        await capture.start();
        capture.mute(current.inputPaused);
      }
      if (current.closed || !mounted.current) return;
      setPhase("connecting");
      const connect = () => {
        if (current.closed) return;
        const url = new URL("/api/voice-calls/ws", window.location.href);
        url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
        const socket = new WebSocket(url.href);
        current.socket = socket;
        current.connectTimer = setTimeout(() => socket.close(), 15000);
        socket.onopen = () => {
          if (current.closed) return;
          if (current.connectTimer) clearTimeout(current.connectTimer);
          send(
            current.hasJob
              ? {
                  type: "resume",
                  id: identifier,
                  csrf,
                  audio_protocol: 2,
                  audio_stream: upload.stream,
                }
              : {
                  type: "start",
                  audio_format: audioFormat,
                  origin: submissionOrigin(),
                  audio_protocol: 2,
                  audio_stream: upload.stream,
                  id: identifier,
                  csrf,
                  conversation_mode: ramble ? "ramble" : "dialogue",
                  topic: ramble ? draft.topic.trim() : "",
                  persona: draft.persona,
                  voice_mode: draft.mode,
                  instruct,
                  reference_id: draft.mode === "reference" ? draft.reference?.id : null,
                  reference_text: draft.mode === "reference" ? draft.referenceText : "",
                  image_agent: !ramble && draft.imageAgent,
                  avatar_id: draft.imageAgent ? draft.avatar?.id : null,
                },
          );
          setPhase("preparing");
        };
        socket.onclose = () => {
          if (current.closed || current.socket !== socket) return;
          upload.disconnect();
          player.stop();
          current.generating = false;
          current.rambleReady = false;
          if (current.ramble) {
            current.ready = false;
            current.ramblePending = false;
            if (mounted.current) setRamblePending(false);
          }
          if (current.connectTimer) clearTimeout(current.connectTimer);
          if (mounted.current) setPhase("reconnecting");
          current.retryTimer = setTimeout(connect, 1000);
        };
        socket.onerror = () => {
          if (!current.closed) socket.close();
        };
        socket.onmessage = (event) => {
          if (current.closed || !mounted.current || current.socket !== socket) return;
          try {
            const value = JSON.parse(String(event.data));
            if (value.type === "input_state") {
              if (value.stream !== upload.stream) throw new Error("录音流不一致");
              current.hasJob = true;
              upload.connect(value.sequence, value.samples);
            } else if (value.type === "input_ack") {
              if (value.stream !== upload.stream) throw new Error("录音确认不一致");
              void upload.acknowledge(value.sequence, value.samples).catch((reason) => {
                if (!current.closed)
                  setError(reason instanceof Error ? reason.message : "录音确认失败，内容已保留");
              });
            } else if (value.type === "input_progress") {
              setRecognitionSeconds(value.recognition_seconds);
            } else if (value.type === "job") {
              current.hasJob = true;
              if ((value.job.chat_revision ?? 0) < current.revision) return;
              current.revision = value.job.chat_revision ?? 0;
              const receivedJob = withDiagnosticErrors(
                value.job as Job,
                diagnosticErrors.current.get(value.job.id),
              );
              setJob(receivedJob);
              setResumeId(value.job.id);
              try {
                localStorage.setItem("voice-call-last-id", value.job.id);
              } catch {
                /* 历史仍可恢复。 */
              }
              if (Array.isArray(value.job.chat_turns)) setTurns(value.job.chat_turns);
              latestOnJob.current(receivedJob);
            } else if (value.type === "ramble_state" && current.ramble) {
              if (value.control_id !== undefined && value.control_id !== current.rambleControl)
                return;
              if (value.control_id === current.rambleControl) {
                current.ramblePending = false;
                setRamblePending(false);
              }
              current.ramblePaused = value.paused === true;
              setRamblePaused(current.ramblePaused);
              if (current.ramblePaused) {
                player.stop();
                current.turn = null;
                current.generating = false;
              }
            } else if (value.type === "diagnostic_error") {
              const message = typeof value.message === "string" ? value.message : "诊断采集失败";
              setError(message);
              if (typeof value.turn_id === "string") {
                const errors =
                  diagnosticErrors.current.get(current.jobId) ?? new Map<string, string>();
                errors.set(value.turn_id, message);
                diagnosticErrors.current.set(current.jobId, errors);
                setJob((previous) =>
                  previous?.id === current.jobId
                    ? withDiagnosticErrors(previous, errors)
                    : previous,
                );
              }
            } else if (
              value.type === "phase" &&
              (!value.turn_id || value.turn_id === current.turn)
            ) {
              if (value.phase === "ended" || value.phase === "failed") {
                fail(
                  current,
                  value.phase === "failed" ? "通话已停止，录音记录已保留" : "通话已结束",
                );
              } else if (value.phase === "ready") {
                current.ready = true;
                if (current.ramble && !current.rambleReady) {
                  current.rambleReady = true;
                  send({ type: "ramble_ready", control_id: current.rambleControl });
                }
                if (!current.player.playing) setPhase("ready");
              } else setPhase(value.phase);
            } else if (value.type === "input_gap") {
              setInputNotice("网络短暂卡顿，已跳过积压音频；请重说刚才那句话，无需挂断。");
            } else if (value.type === "input_focus") {
              current.turn = value.turn_id;
              current.generating = value.generating === true;
              player.begin(value.turn_id);
              if (current.generating) setPhase("thinking");
            } else if (value.type === "speech_start") {
              if (current.ramble && current.ramblePaused) return;
              if (value.automatic) editTurn(value.turn_id, { automatic: true });
              setInputNotice("");
              const previousTurn = current.turn;
              if (previousTurn && (current.generating || player.playing))
                editTurn(previousTurn, { status: "interrupted" });
              current.turn = value.turn_id;
              current.generating = value.automatic === true;
              player.begin(value.turn_id);
              setError("");
              setPhase(value.automatic ? "thinking" : "listening");
            } else if (value.type === "transcript") {
              editTurn(value.turn_id, { user: value.text });
              if (value.turn_id === current.turn) {
                current.generating = true;
                setPhase("thinking");
              }
            } else if (value.type === "delivery" && value.turn_id === current.turn) {
              editTurn(value.turn_id, { voice_instruction: value.instruction });
            } else if (value.type === "text" && value.turn_id === current.turn) {
              setTurns((previous) =>
                previous.map((turn) =>
                  turn.id === value.turn_id ? { ...turn, reply: turn.reply + value.text } : turn,
                ),
              );
            } else if (value.type === "audio" && value.turn_id === current.turn) {
              player.push(value as VoiceAudioPacket);
              setPhase("replying");
            } else if (value.type === "turn_end" && value.turn_id === current.turn) {
              current.generating = false;
              editTurn(value.turn_id, { status: value.status });
              if (!player.playing) setPhase("ready");
            } else if (
              value.type === "error" &&
              (value.fatal || !value.turn_id || value.turn_id === current.turn)
            ) {
              setError(value.message || "通话出现错误，请重试。");
              if (value.fatal) fail(current, value.message || "通话已中断");
            }
          } catch (reason) {
            fail(current, reason instanceof Error ? reason.message : "通话数据无效，请重新开始。");
          }
        };
      };
      connect();
    } catch (reason) {
      fail(
        current,
        reason instanceof Error ? reason.message : "无法使用麦克风，请检查权限后重试。",
      );
    }
  }
  async function releaseSaved() {
    if (!resumeId || releasing) return;
    const abort = new AbortController();
    releaseRequest.current = abort;
    setReleasing(true);
    setError("");
    try {
      const saved = await request<Job>(`/voice-calls/${encodeURIComponent(resumeId)}/end`, csrf, {
        method: "POST",
        body: "{}",
        signal: abort.signal,
      });
      if (!abort.signal.aborted && mounted.current) {
        setJob(saved);
        latestOnJob.current(saved);
        setPhase("ended");
      }
    } catch (reason) {
      if (!abort.signal.aborted)
        setError(reason instanceof Error ? reason.message : "资源释放失败");
    } finally {
      if (!abort.signal.aborted && mounted.current) setReleasing(false);
    }
  }
  return (
    <section className="panel voice-call" aria-label="语音通话">
      <h2>语音通话</h2>
      <label htmlFor="conversation-mode">通话模式</label>
      <select
        id="conversation-mode"
        value={active ? (rambling ? "ramble" : "dialogue") : draft.conversationMode}
        disabled={active}
        onChange={(event) =>
          patch({ conversationMode: event.target.value === "ramble" ? "ramble" : "dialogue" })
        }
      >
        <option value="dialogue">语音对话</option>
        <option value="ramble">碎碎念模式</option>
      </select>
      <p className="hint">
        {rambling
          ? "给个主题，听它一直聊。无需麦克风，也不用你接话。"
          : "开始后直接说话，说完会自动回答；它回答时你也可以开口打断。"}
      </p>
      {draft.conversationMode === "ramble" && !active && (
        <>
          <label htmlFor="ramble-topic">碎碎念主题</label>
          <textarea
            id="ramble-topic"
            value={draft.topic}
            maxLength={500}
            placeholder="比如：下雨天不想上班"
            onChange={(event) => patch({ topic: event.target.value })}
          />
          <p className="hint">每次连接最多30分钟，每条会话最多60段。可随时暂停，继续时接着聊。</p>
        </>
      )}
      <p className="hint">
        每轮回答会根据聊天内容调整语气，同一轮保持稳定；动作和心理描写不会朗读。
      </p>
      {active && rambling && job?.topic && <p>正在聊：{job.topic}</p>}
      {loadingRecovery && <output>正在读取原对话…</output>}
      {!active && resumeId && job && (
        <section aria-label="恢复原对话">
          <p>
            {job.voice_state === "paused"
              ? "原对话已暂停；模型尚未释放时可快速恢复。"
              : "原对话记录已保留，继续时会按需重新准备模型。"}{" "}
            GPU有其他任务时请稍后继续。
          </p>
          <button
            type="button"
            className="primary"
            disabled={
              disabled || releasing || Boolean(unavailableFor(job.conversation_mode === "ramble"))
            }
            onClick={() => void start(resumeId)}
          >
            {job.conversation_mode === "ramble" ? "恢复碎碎念" : "继续通话"}
          </button>
          {job.status === "running" && (
            <button type="button" disabled={releasing} onClick={() => void releaseSaved()}>
              {releasing ? "正在释放模型…" : "结束当前运行并释放显卡"}
            </button>
          )}
        </section>
      )}
      {!rambling && (
        <label htmlFor="voice-image-agent" className="check-label">
          <input
            id="voice-image-agent"
            type="checkbox"
            checked={draft.imageAgent}
            disabled={active || imageBusy}
            onChange={(event) => patch({ imageAgent: event.target.checked })}
          />
          图片Agent模式
        </label>
      )}
      {!rambling && draft.imageAgent && !active && (
        <CharacterImage
          csrf={csrf}
          image={draft.avatar}
          disabled={active}
          onSelect={(avatar) => patch({ avatar })}
          onBusy={setImageBusy}
        />
      )}
      <details open={!active}>
        <summary>人设与声音设置</summary>
        <label htmlFor="voice-persona">通话人物设定</label>
        <textarea
          id="voice-persona"
          value={draft.persona}
          maxLength={4000}
          disabled={active}
          onChange={(event) => patch({ persona: event.target.value })}
        />
        <PromptOptimizer
          id="voice-persona"
          label="通话人物设定"
          value={draft.persona}
          onChange={(persona) => patch({ persona })}
          task="persona"
          model="llm"
          csrf={csrf}
          disabled={active}
        />
        <label htmlFor="voice-mode">通话声音来源</label>
        <select
          id="voice-mode"
          value={draft.mode}
          disabled={active}
          onChange={(event) =>
            patch({ mode: event.target.value === "reference" ? "reference" : "description" })
          }
        >
          <option value="description">文字设计音色</option>
          <option value="reference">参考音频克隆</option>
        </select>
        {draft.mode === "reference" && (
          <ChatVoiceReference
            idPrefix="voice-call"
            csrf={csrf}
            reference={draft.reference}
            text={draft.referenceText}
            disabled={active}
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
        <label htmlFor="voice-instruct">
          {draft.mode === "reference" ? "通话声音表达补充（可选）" : "通话音色描述"}
        </label>
        <textarea
          id="voice-instruct"
          value={instruct}
          maxLength={1000}
          disabled={active}
          onChange={(event) =>
            patch(
              draft.mode === "reference"
                ? { referenceInstruct: event.target.value }
                : { instruct: event.target.value },
            )
          }
        />
        <p className="hint">
          {rambling
            ? "碎碎念不录音，声音使用本地模型；"
            : "通话识别使用本地 Qwen3-ASR 0.6B（中文、CPU），声音使用本地模型；"}
          人设、主题或问题文字及字符预算内的对话发送至已配置的
          LLM。默认保留10000字符，超过后按整轮收缩。
        </p>
        <PromptOptimizer
          id="voice-instruct"
          label="通话声音指令"
          value={instruct}
          onChange={(value) =>
            patch(draft.mode === "reference" ? { referenceInstruct: value } : { instruct: value })
          }
          task={draft.mode === "reference" ? "voice_expression" : "voice_design"}
          model="breeze2"
          csrf={csrf}
          disabled={active}
          parameters={{ voice_mode: draft.mode }}
          contextKey={draft.reference?.id}
        />
      </details>
      <output className="voice-call-state">
        {rambling && active
          ? ramblePaused
            ? "碎碎念已暂停"
            : phase === "ready"
              ? "准备接着聊…"
              : phase === "replying"
                ? "正在碎碎念"
                : (phaseNames[phase] ?? phase)
          : muted
            ? "麦克风已静音"
            : (phaseNames[phase] ?? phase)}
      </output>
      <div className="batch-actions">
        {!active ? (
          <button
            type="button"
            className="primary"
            disabled={disabled || !valid || Boolean(unavailable)}
            onClick={() => void start()}
          >
            {draft.conversationMode === "ramble" ? "开始碎碎念" : "开始语音通话"}
          </button>
        ) : (
          <>
            {rambling ? (
              <button
                type="button"
                disabled={!runtime.current?.ready || ramblePending}
                onClick={() => {
                  const current = runtime.current;
                  if (current?.socket?.readyState !== 1 || current.ramblePending) return;
                  current.ramblePending = true;
                  setRamblePending(true);
                  if (!ramblePaused) {
                    current.ramblePaused = true;
                    current.turn = null;
                    current.generating = false;
                    current.player.stop();
                    setRamblePaused(true);
                  }
                  current.socket.send(
                    JSON.stringify({
                      type: ramblePaused ? "ramble_continue" : "ramble_pause",
                      control_id: ++current.rambleControl,
                    }),
                  );
                }}
              >
                {ramblePaused ? "继续碎碎念" : "暂停碎碎念"}
              </button>
            ) : (
              <button
                type="button"
                onClick={() => {
                  const next = !muted;
                  if (runtime.current) {
                    runtime.current.userMuted = next;
                    runtime.current.capture.mute(next || runtime.current.inputPaused);
                    if (next) runtime.current.upload.boundary();
                  }
                  setMuted(next);
                }}
              >
                {muted ? "取消静音" : "静音麦克风"}
              </button>
            )}
            <button type="button" className="danger" onClick={hangup}>
              挂断
            </button>
          </>
        )}
      </div>
      {unavailable && <p className="hint">{unavailable}</p>}
      {active && uploadState?.paused && (
        <div>
          <output>
            录音已暂停：{uploadState.storageError ? "本地暂存失败" : "未确认上传录音已接近60秒上限"}
            ，已有录音保留。请暂时停止说话。
          </output>
          <button
            type="button"
            disabled={uploadState.pendingSeconds >= 59.8 && !uploadState.storageError}
            onClick={() => {
              const upload = runtime.current?.upload;
              if (uploadState.storageError)
                void upload
                  ?.retryStorage()
                  .then(() => setError(""))
                  .catch(() => setError("本地保存仍失败，请保留此页面并检查存储空间。"));
              else upload?.resumeCapture();
            }}
          >
            {uploadState.storageError ? "重试保存录音" : "恢复收音"}
          </button>
        </div>
      )}
      {uploadState && uploadState.pendingSeconds >= 5 && (
        <output>
          录音正在暂存：尚有{uploadState.pendingSeconds.toFixed(1)}
          秒未确认上传，网络恢复后按顺序补传。
        </output>
      )}
      {active && !rambling && uploadState && (
        <details>
          <summary>通话状态</summary>
          <p>
            未确认上传：{uploadState.pendingSeconds.toFixed(1)} / 60 秒；已确认上传：
            {(uploadState.confirmedSamples / 16000).toFixed(1)} 秒；待识别：
            {recognitionSeconds.toFixed(1)} 秒。
          </p>
        </details>
      )}
      {recognitionSeconds > 0 && active && (
        <output>正在识别，尚有约{recognitionSeconds.toFixed(1)}秒录音待处理。</output>
      )}
      {!active && uploadState && uploadState.pendingSeconds > 0 && (
        <output>
          尚有{uploadState.pendingSeconds.toFixed(1)}秒未确认录音保留在浏览器，继续此对话可补传。
        </output>
      )}
      {active && inputNotice && <output>{inputNotice}</output>}
      {error && <p role="alert">{error}</p>}
      {job && <VoiceImages job={job} />}
      <LlmUsageDetails turns={job?.chat_turns} />
      {job && (
        <VoiceDiagnostics
          jobId={job.id}
          turns={job.chat_turns}
          unavailable={
            job.hidden ||
            job.delete_outputs_pending ||
            (job.status === "deleted" && !job.cleanup_requested)
          }
        />
      )}
      {job?.audio_protocol === 2 &&
        (uploadState?.confirmedSamples ?? job.input_samples ?? 0) > 0 && (
          <a href={`/api/voice-calls/${encodeURIComponent(job.id)}/recording.wav`}>
            下载已保存的原始录音
          </a>
        )}
      {turns.length > 0 && (
        <section ref={transcript} className="chat-transcript" aria-label="本次通话字幕">
          {turns.map((turn) => (
            <div className="chat-turn" key={turn.id}>
              {turn.automatic ? (
                <p className="hint">自动续讲</p>
              ) : (
                <p>
                  <strong>我：</strong>
                  <span>{turn.user || "正在听…"}</span>
                </p>
              )}
              {turn.reply && (
                <p>
                  <strong>对方：</strong>
                  <span>{turn.reply}</span>
                </p>
              )}
              {turn.voice_instruction && <p className="hint">本轮语气：{turn.voice_instruction}</p>}
              {turn.status === "interrupted" && <p className="hint">回答已打断。</p>}
            </div>
          ))}
        </section>
      )}
      {active && !rambling && (
        <details>
          <summary>文字补充或纠错</summary>
          <label htmlFor="voice-text">补充问题</label>
          <textarea
            id="voice-text"
            value={text}
            maxLength={500}
            onChange={(event) => setText(event.target.value)}
          />
          <button
            type="button"
            disabled={!text.trim() || !runtime.current?.ready}
            onClick={() => {
              const current = runtime.current;
              if (current?.socket?.readyState !== 1 || !text.trim()) return;
              current.socket.send(
                JSON.stringify({ type: "text", id: createJobId(), text: text.trim() }),
              );
              setText("");
            }}
          >
            发送补充
          </button>
        </details>
      )}
    </section>
  );
}

export function VoiceCallHistory({
  job,
  onResume,
  onRelease,
}: {
  job: Job;
  onResume?: (job: Job) => void;
  onRelease?: (job: Job) => void;
}) {
  return (
    <section aria-label="语音通话记录">
      {job.conversation_mode === "ramble" && <p>碎碎念主题：{job.topic}</p>}
      {job.audio_protocol === 2 &&
        (job.input_samples ?? 0) > 0 &&
        !job.hidden &&
        job.status !== "deleted" && (
          <a href={`/api/voice-calls/${encodeURIComponent(job.id)}/recording.wav`}>下载原始录音</a>
        )}
      {onResume && !job.hidden && !["deleted", "delete_failed"].includes(job.status) && (
        <button type="button" onClick={() => onResume(job)}>
          继续此对话
        </button>
      )}
      {onRelease && job.status === "running" && (
        <button type="button" onClick={() => onRelease(job)}>
          结束当前运行并释放显卡
        </button>
      )}
      <VoiceImages job={job} />
      <LlmUsageDetails turns={job.chat_turns} />
      <VoiceDiagnostics
        jobId={job.id}
        turns={job.chat_turns}
        unavailable={
          job.hidden ||
          job.delete_outputs_pending ||
          (job.status === "deleted" && !job.cleanup_requested)
        }
      />
      {job.prepare_seconds != null && (
        <p className="hint">本次准备 {job.prepare_seconds.toFixed(1)} 秒</p>
      )}
      <details>
        <summary>本次人设与声音</summary>
        <p style={{ whiteSpace: "pre-wrap" }}>{job.persona}</p>
        <p>
          {job.voice_mode === "reference" ? "参考音频克隆" : "文字设计音色"} · {job.instruct}
        </p>
      </details>
      {job.chat_turns?.map((turn, index) => (
        <div className="chat-turn" key={turn.id}>
          {turn.automatic ? (
            <p className="hint">自动续讲 · 第{index + 1}段</p>
          ) : (
            <p>
              <strong>我：</strong>
              {turn.user}
            </p>
          )}
          <p>
            <strong>对方：</strong>
            {turn.reply}
          </p>
          {turn.voice_instruction && <p className="hint">本轮语气：{turn.voice_instruction}</p>}
          {turn.status === "interrupted" && <p className="hint">回答已打断。</p>}
          {turn.error && <p>{turn.error}</p>}
          {turn.chunks
            .filter((chunk) =>
              job.outputs.some((file) => file.id === chunk.file_id && !file.deleted),
            )
            .map((chunk) => (
              <div key={chunk.file_id}>
                <p className="hint" style={{ overflowWrap: "anywhere" }}>
                  {job.outputs.find((file) => file.id === chunk.file_id)?.name}
                </p>
                <AudioPlayer
                  id={chunk.file_id}
                  label={`第${index + 1}轮语音片段${chunk.index + 1}`}
                />
                <a href={`/api/files/${encodeURIComponent(chunk.file_id)}?download=true`}>
                  下载第{index + 1}轮语音片段{chunk.index + 1}
                </a>
              </div>
            ))}
        </div>
      ))}
    </section>
  );
}
