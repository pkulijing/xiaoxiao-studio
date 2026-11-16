import { useEffect, useRef, useState } from "react";
import { AudioPlayer } from "./AudioPlayer";
import { type ImageFile, isAudio, type Job } from "./api";
import { ChatVoiceReference } from "./ChatVoiceReference";
import { createJobId } from "./id";
import { readStored } from "./storage";
import { CharacterImage, VoiceImages } from "./VoiceImages";
import { VoiceCapture } from "./voiceCapture";
import { type VoiceAudioPacket, VoicePlayback } from "./voicePlayback";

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
  disconnected: "连接已断开，请重新开始通话",
};
type Draft = {
  persona: string;
  mode: "reference" | "description";
  instruct: string;
  referenceInstruct: string;
  reference: ImageFile | null;
  referenceText: string;
  imageAgent: boolean;
  avatar: ImageFile | null;
};
type Turn = { id: string; user: string; reply: string; status: string };
type Runtime = {
  capture: VoiceCapture;
  player: VoicePlayback;
  socket: WebSocket | null;
  turn: string | null;
  ready: boolean;
  closed: boolean;
  generating: boolean;
  connectTimer: ReturnType<typeof setTimeout> | null;
};

function dispose(runtime: Runtime) {
  if (runtime.closed) return;
  runtime.closed = true;
  runtime.ready = false;
  if (runtime.connectTimer) clearTimeout(runtime.connectTimer);
  runtime.capture.close();
  runtime.player.close();
  if (runtime.socket) {
    const socket = runtime.socket;
    socket.onmessage = socket.onopen = socket.onclose = socket.onerror = null;
    if (socket.readyState === 1) socket.send(JSON.stringify({ type: "end" }));
    socket.close();
  }
}

export function VoiceCall({
  csrf,
  disabled,
  onJob,
}: {
  csrf: string | null;
  disabled: boolean;
  onJob: (job: Job) => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => ({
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
  const [error, setError] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState("");
  const [imageBusy, setImageBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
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
      if (runtime.current) dispose(runtime.current);
    };
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem("voice-call-draft", JSON.stringify(draft));
    } catch {
      /* 草稿持久化失败不影响通话。 */
    }
  }, [draft]);
  const unavailable = !globalThis.isSecureContext
    ? "麦克风需要 HTTPS 或本机 localhost；请在安全地址打开语音通话。"
    : !navigator.mediaDevices?.getUserMedia ||
        typeof AudioContext === "undefined" ||
        typeof WebSocket === "undefined"
      ? "当前浏览器不支持语音通话，请使用支持麦克风的现代浏览器。"
      : "";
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
    (!draft.imageAgent ||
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
    if (runtime.current) dispose(runtime.current);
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
  async function start() {
    if ((runtime.current && !runtime.current.closed) || disabled || !valid || unavailable) return;
    setActive(true);
    setMuted(false);
    setError("");
    setTurns([]);
    setJob(null);
    setPhase("microphone");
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
    const capture = new VoiceCapture((packet) => {
      if (current.closed || !current.ready || current.socket?.readyState !== 1) return;
      if (current.socket.bufferedAmount > 128000) {
        fail(current, "网络发送积压，已停止录音；请重新开始通话。");
        return;
      }
      current.socket.send(packet);
    });
    current = {
      capture,
      player,
      socket: null,
      turn: null,
      ready: false,
      closed: false,
      generating: false,
      connectTimer: null,
    };
    runtime.current = current;
    try {
      await player.unlock();
      if (current.closed) return;
      await capture.start();
      if (current.closed || !mounted.current) return;
      setPhase("connecting");
      const url = new URL("/api/voice-calls/ws", window.location.href);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      const socket = new WebSocket(url.href);
      current.socket = socket;
      current.connectTimer = setTimeout(() => fail(current, "通话连接超时，请重试。"), 15000);
      socket.onopen = () => {
        if (current.closed) return;
        if (current.connectTimer) clearTimeout(current.connectTimer);
        send({
          type: "start",
          id: createJobId(),
          csrf,
          persona: draft.persona,
          voice_mode: draft.mode,
          instruct,
          reference_id: draft.mode === "reference" ? draft.reference?.id : null,
          reference_text: draft.mode === "reference" ? draft.referenceText : "",
          image_agent: draft.imageAgent,
          avatar_id: draft.imageAgent ? draft.avatar?.id : null,
        });
        setPhase("preparing");
      };
      socket.onclose = () => fail(current, "通话连接已断开；未自动重发问题，请重新开始通话。");
      socket.onerror = () => fail(current, "无法连接语音服务，请确认网站可用后重试。");
      socket.onmessage = (event) => {
        if (current.closed || !mounted.current) return;
        try {
          const value = JSON.parse(String(event.data));
          if (value.type === "job") {
            setJob(value.job as Job);
            latestOnJob.current(value.job as Job);
          } else if (value.type === "phase" && (!value.turn_id || value.turn_id === current.turn)) {
            if (value.phase === "ready") {
              current.ready = true;
              if (!current.player.playing) setPhase("ready");
            } else setPhase(value.phase);
          } else if (value.type === "speech_start") {
            const previousTurn = current.turn;
            if (previousTurn && (current.generating || player.playing))
              editTurn(previousTurn, { status: "interrupted" });
            current.turn = value.turn_id;
            current.generating = false;
            player.begin(value.turn_id);
            setError("");
            setPhase("listening");
          } else if (value.type === "transcript" && value.turn_id === current.turn) {
            editTurn(value.turn_id, { user: value.text });
            current.generating = true;
            setPhase("thinking");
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
    } catch (reason) {
      fail(
        current,
        reason instanceof Error ? reason.message : "无法使用麦克风，请检查权限后重试。",
      );
    }
  }
  return (
    <section className="panel voice-call" aria-label="语音通话">
      <h2>语音通话</h2>
      <p className="hint">开始后直接说话，说完会自动回答；它回答时你也可以开口打断。</p>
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
      {draft.imageAgent && !active && (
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
          通话识别使用本地 Qwen3-ASR
          0.6B（中文、CPU），声音使用本地模型；人设、问题文字和最近对话发送至已配置的 DeepSeek。
        </p>
      </details>
      <output className="voice-call-state">
        {muted ? "麦克风已静音" : (phaseNames[phase] ?? phase)}
      </output>
      <div className="batch-actions">
        {!active ? (
          <button
            type="button"
            className="primary"
            disabled={disabled || !valid || Boolean(unavailable)}
            onClick={() => void start()}
          >
            开始语音通话
          </button>
        ) : (
          <>
            <button
              type="button"
              onClick={() => {
                const next = !muted;
                runtime.current?.capture.mute(next);
                if (runtime.current?.socket?.readyState === 1)
                  runtime.current.socket.send(JSON.stringify({ type: "mute", muted: next }));
                setMuted(next);
              }}
            >
              {muted ? "取消静音" : "静音麦克风"}
            </button>
            <button type="button" className="danger" onClick={hangup}>
              挂断
            </button>
          </>
        )}
      </div>
      {unavailable && <p className="hint">{unavailable}</p>}
      {error && <p role="alert">{error}</p>}
      {job && <VoiceImages job={job} />}
      {turns.length > 0 && (
        <section ref={transcript} className="chat-transcript" aria-label="本次通话字幕">
          {turns.map((turn) => (
            <div className="chat-turn" key={turn.id}>
              <p>
                <strong>我：</strong>
                <span>{turn.user || "正在听…"}</span>
              </p>
              {turn.reply && (
                <p>
                  <strong>对方：</strong>
                  <span>{turn.reply}</span>
                </p>
              )}
              {turn.status === "interrupted" && <p className="hint">回答已打断。</p>}
            </div>
          ))}
        </section>
      )}
      {active && (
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

export function VoiceCallHistory({ job }: { job: Job }) {
  return (
    <section aria-label="语音通话记录">
      <VoiceImages job={job} />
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
          <p>
            <strong>我：</strong>
            {turn.user}
          </p>
          <p>
            <strong>对方：</strong>
            {turn.reply}
          </p>
          {turn.status === "interrupted" && <p className="hint">回答已打断。</p>}
          {turn.error && <p>{turn.error}</p>}
          {turn.chunks
            .filter((chunk) =>
              job.outputs.some((file) => file.id === chunk.file_id && !file.deleted),
            )
            .map((chunk) => (
              <div key={chunk.file_id}>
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
