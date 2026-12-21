import { useCallback, useEffect, useRef, useState } from "react";
import { Assets } from "./Assets";
import { AudioComposer } from "./AudioComposer";
import { AudioPlayer, pauseAudioPlayers } from "./AudioPlayer";
import { AudioTools } from "./AudioTools";
import { ChatComposer, ChatPanel } from "./AvatarChat";
import {
  ApiError,
  type EditModel,
  type ImageFile,
  isAudio,
  type Job,
  type JobDeleteResult,
  type Origin,
  type OriginFilter,
  type OriginResult,
  request,
  type Session,
  submissionOrigin,
  type VideoModel,
  type Workflow,
} from "./api";
import { type AudioFormat, readAudioFormat, saveAudioFormat } from "./audioFormat";
import { GpuStatus } from "./GpuStatus";
import { createJobId } from "./id";
import { imageAspects } from "./imageAspects";
import { JobProgress } from "./JobProgress";
import { LipSyncComposer } from "./LipSyncComposer";
import { LiveAvatarComposer, LiveAvatarPlayer } from "./LiveAvatar";
import { LongVideoComposer, LongVideoControls } from "./LongVideoComposer";
import { MediaInput } from "./MediaInput";
import { MobileTools } from "./MobileTools";
import { ModelServices } from "./ModelServices";
import { MusicBlindApp } from "./MusicBlind";
import { MusicComposer } from "./MusicComposer";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { OriginOptions, OriginProvider, useOriginScope } from "./OriginScope";
import { PromptOptimizer } from "./PromptOptimizer";
import { QuarkLibrary } from "./QuarkLibrary";
import {
  type ComposerDraft,
  type PendingSubmission,
  readPendingSubmission,
  readSelection,
  readStored,
} from "./storage";
import { useStudioJobs } from "./useStudioJobs";
import { VideoClipMaker } from "./VideoClipMaker";
import { VideoHeadSwapControls } from "./VideoHeadSwapControls";
import { isFlashModel, VideoOptions, videoModelNames } from "./VideoOptions";
import { VoiceCall, VoiceCallHistory } from "./VoiceCall";

const statusNames: Record<Job["status"], string> = {
  waiting: "等待执行",
  cancelled: "已取消",
  submitting: "正在提交",
  queued: "排队中",
  running: "正在生成",
  paused: "已暂停，可继续",
  completed: "已完成",
  failed: "生成失败",
  unknown: "状态待确认",
  deleted: "电脑副本已删除",
  delete_failed: "部分文件未删除",
};
const workflowNames: Record<Workflow, string> = {
  moss: "MOSS 生图",
  h3_image: "H3 生图",
  z_image: "Z-Image 生图",
  sensenova: "SenseNova U1.6 生图",
  qwen: "图片换头",
  i2i: "图片编辑",
  i2v: "图生视频",
  video_head_swap: "视频换头",
  video_motion_transfer: "动作迁移",
  lip_sync: "语音驱动人像",
  long_video: "分段长视频",
  live_avatar: "持续口播",
  avatar_chat: "数字人对话",
  voice_chat: "语音通话",
  tts: "文字生成语音",
  voice_convert: "声音转换",
  music: "音乐生成",
};
const submitNames: Record<Workflow, string> = {
  moss: "开始生成",
  h3_image: "开始生成",
  z_image: "开始生成",
  sensenova: "开始生成",
  qwen: "开始换头",
  i2i: "开始编辑",
  i2v: "生成视频",
  video_head_swap: "开始视频换头",
  video_motion_transfer: "开始动作迁移",
  lip_sync: "生成对口型视频",
  long_video: "生成分段长视频",
  live_avatar: "开始持续口播",
  avatar_chat: "准备数字人对话",
  voice_chat: "开始语音通话",
  tts: "生成语音",
  voice_convert: "开始声音转换",
  music: "生成音乐",
};
const activeStatuses = new Set(["waiting", "submitting", "queued", "running", "unknown"]);
const editModelNames: Record<EditModel, string> = {
  qwen: "千问",
  moss: "MOSS",
  h3_image: "H3-Image",
  sensenova: "SenseNova U1.6",
};
const generationWorkflows = new Set<Workflow>(["moss", "h3_image", "z_image", "sensenova"]);
function errorText(error: unknown) {
  return error instanceof Error ? error.message : "操作失败，请重试";
}
export default function App() {
  if (new URLSearchParams(window.location.search).get("tool") === "video-mp3") {
    return <MobileTools />;
  }
  if (new URLSearchParams(window.location.search).get("music_blind") === "1") {
    return <MusicBlindApp />;
  }
  return (
    <OriginProvider>
      <Studio />
    </OriginProvider>
  );
}

function Studio() {
  const { origin, setOrigin } = useOriginScope();
  const [originResults, setOriginResults] = useState<OriginResult[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [password, setPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [draft] = useState(() => readStored<ComposerDraft>("studio-draft"));
  const [workflow, setWorkflow] = useState<Workflow>(
    () =>
      draft?.workflow ?? (readSelection().target || readSelection().reference ? "qwen" : "moss"),
  );
  const [prompt, setPrompt] = useState(draft?.prompt ?? "");
  const [headSwapDescription, setHeadSwapDescription] = useState(draft?.headSwapDescription ?? "");
  const [motionTransferPrompt, setMotionTransferPrompt] = useState(
    draft?.motionTransferPrompt ?? "",
  );
  const [motionTransferCapability, setMotionTransferCapability] = useState<{
    available: boolean;
    reason?: string | null;
  } | null>(null);
  const [motionTransferCapError, setMotionTransferCapError] = useState("");
  const [motionTransferCapRev, setMotionTransferCapRev] = useState(0);
  const [aspect, setAspect] = useState(draft?.aspect ?? "portrait");
  const [seed, setSeed] = useState(draft?.seed ?? "");
  const [fast, setFast] = useState(draft?.fast ?? true);
  const [selfCorrection, setSelfCorrection] = useState(draft?.self_correction ?? false);
  const [editModel, setEditModel] = useState<EditModel>(
    draft?.edit_model === "moss" ||
      draft?.edit_model === "h3_image" ||
      draft?.edit_model === "sensenova"
      ? draft.edit_model
      : "qwen",
  );
  const [generationModel, setGenerationModel] = useState<
    "moss" | "h3_image" | "z_image" | "sensenova"
  >(
    draft?.workflow === "h3_image" ||
      draft?.workflow === "z_image" ||
      draft?.workflow === "sensenova"
      ? draft.workflow
      : (draft?.generation_model ?? "moss"),
  );
  const [editTask, setEditTask] = useState<"edit" | "identity">(draft?.edit_task ?? "edit");
  const [headSwapModel, setHeadSwapModel] = useState<EditModel>(draft?.head_swap_model ?? "qwen");
  const isGeneration = generationWorkflows.has(workflow);
  const isSenseNova = workflow === "sensenova" || (workflow === "i2i" && editModel === "sensenova");
  const [seconds, setSeconds] = useState(draft?.seconds ?? 5);
  const [videoModel, setVideoModel] = useState<VideoModel>(draft?.video_model ?? "h3");
  const [videoSteps, setVideoSteps] = useState(draft?.video_steps ?? 6);
  const [videoReady, setVideoReady] = useState(false);
  const [target, setTarget] = useState<ImageFile | null>(() => readSelection().target);
  const [videoTarget, setVideoTarget] = useState<ImageFile | null>(
    () => readSelection().videoTarget ?? null,
  );
  const [videoClip, setVideoClip] = useState<{ source?: ImageFile } | null>(null);
  const [reference, setReference] = useState<ImageFile | null>(() => readSelection().reference);
  const [lipAudio, setLipAudio] = useState<ImageFile | null>(
    () => readSelection().lipAudio ?? null,
  );
  const [musicReuse, setMusicReuse] = useState<Job | null>(null);
  const [domain, setDomain] = useState<"image" | "video" | "audio" | "music">(() => {
    const saved = localStorage.getItem("studio-domain");
    if (saved === "image" || saved === "video" || saved === "audio" || saved === "music")
      return saved;
    return [
      "i2v",
      "video_head_swap",
      "video_motion_transfer",
      "lip_sync",
      "long_video",
      "live_avatar",
      "avatar_chat",
    ].includes(draft?.workflow ?? "")
      ? "video"
      : "image";
  });
  useEffect(() => {
    localStorage.setItem("studio-domain", domain);
  }, [domain]);
  const [audioView, setAudioView] = useState<"compose" | "call" | "tools">("compose");
  const [audioFormat, setAudioFormat] = useState<AudioFormat>(readAudioFormat);
  const [audioWorkflow, setAudioWorkflow] = useState<"tts" | "voice_convert">(() =>
    readStored<{ workflow?: "tts" | "voice_convert" }>("studio-audio-draft")?.workflow ===
    "voice_convert"
      ? "voice_convert"
      : "tts",
  );
  const [view, setView] = useState<"studio" | "assets" | "jobs" | "references" | "models">(
    "studio",
  );
  useEffect(() => {
    void view;
    void domain;
    pauseAudioPlayers();
  }, [view, domain]);
  const isVideoTargetWorkflow =
    workflow === "video_head_swap" || workflow === "video_motion_transfer";
  useEffect(() => {
    if (
      view !== "studio" ||
      domain !== "video" ||
      !isVideoTargetWorkflow ||
      !session?.authenticated
    )
      setVideoClip(null);
  }, [view, domain, isVideoTargetWorkflow, session?.authenticated]);
  useEffect(() => {
    void motionTransferCapRev;
    if (
      view !== "studio" ||
      domain !== "video" ||
      workflow !== "video_motion_transfer" ||
      !session?.authenticated
    )
      return;
    const controller = new AbortController();
    setMotionTransferCapError("");
    request<{ available: boolean; reason?: string | null }>("/motion-transfer/capabilities", null, {
      signal: controller.signal,
    })
      .then((res) => {
        if (!controller.signal.aborted) setMotionTransferCapability(res);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setMotionTransferCapability(null);
          setMotionTransferCapError("暂时无法核对动作迁移后端，可稍后刷新状态。");
        }
      });
    return () => controller.abort();
  }, [view, domain, workflow, session?.authenticated, motionTransferCapRev]);
  const [picker, setPicker] = useState<"target" | "reference" | null>(null);
  const [assetRevision, setAssetRevision] = useState(0);
  const [linkedJob, setLinkedJob] = useState<Job | null>(null);
  useEffect(() => {
    void origin;
    setLinkedJob(null);
  }, [origin]);
  const audioWorkflowChanged = useCallback(
    (next: "tts" | "voice_convert") => {
      if (next !== audioWorkflow) setLinkedJob(null);
      setAudioWorkflow(next);
    },
    [audioWorkflow],
  );
  const voiceJobId = useRef<string | null>(null);
  const [voiceResumeId, setVoiceResumeId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [uploading, setUploading] = useState<string | null>(null);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress>(initialUploadProgress);
  const uploadController = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      uploadController.current?.abort();
      uploadController.current = null;
    },
    [],
  );
  const [uploadFeedback, setUploadFeedback] = useState<{ kind: string; text: string } | null>(null);
  useEffect(() => {
    void view;
    void domain;
    void workflow;
    void session?.authenticated;
    uploadController.current?.abort();
    uploadController.current = null;
    setUploading(null);
    setUploadFeedback(null);
  }, [view, domain, workflow, session?.authenticated]);
  const [message, setMessage] = useState("");
  const [notice, setNotice] = useState("");
  const [deletionResults, setDeletionResults] = useState<
    { id: string; name: string; deleted: boolean; error: string | null }[]
  >([]);
  const [health, setHealth] = useState("正在连接电脑…");
  const [realtimeAvailable, setRealtimeAvailable] = useState(true);
  const [confirmJob, setConfirmJob] = useState<Job | null>(null);
  const [selectedJobs, setSelectedJobs] = useState<string[]>([]);
  const [jobResults, setJobResults] = useState<JobDeleteResult[]>([]);
  const [theme, setTheme] = useState(() => localStorage.getItem("studio-theme") || "dark");
  const [pendingSubmission, setPendingSubmission] = useState<PendingSubmission | null>(() =>
    readPendingSubmission(),
  );
  const pendingRef = useRef(pendingSubmission);
  const savePending = useCallback((value: PendingSubmission | null) => {
    if (value) localStorage.setItem("studio-pending", JSON.stringify(value));
    else localStorage.removeItem("studio-pending");
    pendingRef.current = value;
    setPendingSubmission(value);
  }, []);
  const filesChanged = useCallback(() => setAssetRevision((value) => value + 1), []);
  const confirmed = useCallback(
    (id: string) => {
      if (pendingRef.current?.id === id) savePending(null);
    },
    [savePending],
  );
  const historyWorkflow =
    view === "jobs"
      ? null
      : domain === "audio"
        ? audioView === "call"
          ? "voice_chat"
          : audioWorkflow
        : domain === "music"
          ? "music"
          : generationWorkflows.has(workflow)
            ? "image_generation"
            : workflow;
  const historyLabel = historyWorkflow
    ? `${historyWorkflow === "image_generation" ? "图片生图" : workflowNames[historyWorkflow]}的历史工作`
    : "全部工作";
  const history = useStudioJobs(
    Boolean(session?.authenticated),
    pendingSubmission?.id ?? null,
    confirmed,
    filesChanged,
    view === "studio" || view === "jobs",
    historyWorkflow,
    origin,
  );
  const jobs = (linkedJob ? [history.latestJob(linkedJob.id) ?? linkedJob] : history.jobs).filter(
    (job) => !job.hidden && !history.isHidden(job.id),
  );
  useEffect(() => {
    void history.page;
    void view;
    void linkedJob;
    void historyWorkflow;
    void origin;
    setSelectedJobs([]);
  }, [history.page, view, linkedJob, historyWorkflow, origin]);
  useEffect(() => {
    const visible = new Set(linkedJob ? [linkedJob.id] : history.jobs.map((job) => job.id));
    setSelectedJobs((old) => {
      const remaining = old.filter((id) => visible.has(id));
      return remaining.length === old.length ? old : remaining;
    });
  }, [history.jobs, linkedJob]);
  function markFilesDeleted(ids: string[]) {
    if (!ids.length) return;
    const deletedIds = new Set(ids);
    history.markFilesDeleted(ids);
    setTarget((current) => (current && deletedIds.has(current.id) ? null : current));
    setReference((current) => (current && deletedIds.has(current.id) ? null : current));
    setVideoTarget((current) => (current && deletedIds.has(current.id) ? null : current));
    setLipAudio((current) => (current && deletedIds.has(current.id) ? null : current));
  }
  async function removeJobs(ids: string[], batch = false) {
    if (
      !ids.length ||
      !window.confirm(
        `删除这 ${ids.length} 条作业及其生成输出（图片、视频和空输出目录）？此操作不可恢复。上传输入图、参考图保留，被其他作业引用的原图受保护。正在生成的作业会先从历史移除，不会取消生成，结束或确认失联后自动清理输出。`,
      )
    )
      return;
    await action(async () => {
      const response =
        ids.length === 1 && !batch
          ? {
              results: [
                await request<JobDeleteResult>(`/jobs/${encodeURIComponent(ids[0])}`, csrf, {
                  method: "DELETE",
                }),
              ],
            }
          : await request<{ results: JobDeleteResult[] }>("/jobs/delete", csrf, {
              method: "POST",
              body: JSON.stringify({ ids }),
            });
      setJobResults(response.results);
      markFilesDeleted(
        response.results.flatMap((item) =>
          (item.file_results ?? []).filter((file) => file.deleted).map((file) => file.id),
        ),
      );
      const removed = response.results.filter((item) => item.deleted).map((item) => item.id);
      history.removeJobs(removed);
      for (const id of removed) confirmed(id);
      setSelectedJobs((old) => old.filter((id) => !removed.includes(id)));
      if (linkedJob && removed.includes(linkedJob.id)) setLinkedJob(null);
      history.refresh();
      filesChanged();
    });
  }
  const assetsChanged = (deletedId?: string) => {
    filesChanged();
    if (deletedId) {
      markFilesDeleted([deletedId]);
      history.refresh();
    }
  };
  async function moveJobs(next: Origin) {
    if (!selectedJobs.length) return;
    await action(async () => {
      const result = await request<{ results: OriginResult[] }>("/origins", csrf, {
        method: "POST",
        body: JSON.stringify({ kind: "jobs", ids: selectedJobs, origin: next }),
      });
      setOriginResults(result.results);
      const changed = result.results
        .filter((item) => item.status === "changed")
        .map((item) => item.id);
      setSelectedJobs((old) => old.filter((id) => !changed.includes(id)));
      if (linkedJob && changed.includes(linkedJob.id)) setLinkedJob(null);
      history.showLatest();
      filesChanged();
    });
  }
  useEffect(() => {
    localStorage.setItem(
      "studio-draft",
      JSON.stringify({
        workflow,
        prompt,
        headSwapDescription,
        motionTransferPrompt,
        aspect,
        seed,
        fast,
        self_correction: selfCorrection,
        seconds,
        video_model: videoModel,
        video_steps: videoSteps,
        edit_model: editModel,
        edit_task: editTask,
        generation_model: generationModel,
        head_swap_model: headSwapModel,
      }),
    );
  }, [
    workflow,
    prompt,
    headSwapDescription,
    motionTransferPrompt,
    aspect,
    seed,
    fast,
    selfCorrection,
    seconds,
    videoModel,
    videoSteps,
    editModel,
    editTask,
    generationModel,
    headSwapModel,
  ]);
  const csrf = session?.csrf_token ?? null;
  useEffect(() => {
    const requireLogin = () => {
      setSession({ authenticated: false, csrf_token: null });
      setNotice("会话已过期，请重新输入口令。待确认任务与选图会保留。");
    };
    window.addEventListener("studio-auth-required", requireLogin);
    return () => window.removeEventListener("studio-auth-required", requireLogin);
  }, []);
  useEffect(() => {
    localStorage.setItem(
      "studio-selection",
      JSON.stringify({ target, reference, videoTarget, lipAudio }),
    );
  }, [target, reference, videoTarget, lipAudio]);
  useEffect(() => {
    localStorage.setItem("studio-theme", theme);
    const media = theme === "system" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    const apply = () => {
      const dark = media ? media.matches : theme !== "light";
      document.documentElement.dataset.theme = dark ? "dark" : "light";
      document.documentElement.classList.toggle("dark", dark);
    };
    apply();
    media?.addEventListener("change", apply);
    return () => media?.removeEventListener("change", apply);
  }, [theme]);
  useEffect(() => {
    let live = true;
    request<Session>("/session")
      .then((s) => {
        if (live) setSession(s);
      })
      .catch((e) => {
        if (live) setMessage(errorText(e));
      });
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    if (!session?.authenticated) return;
    let live = true;
    const refreshHealth = () => {
      if (document.visibilityState === "hidden") return;
      void request<{
        comfy_available: boolean;
        message?: string;
        mode?: "local" | "remote";
        agent_label?: string | null;
        realtime_available?: boolean;
      }>("/health")
        .then((state) => {
          if (!live) return;
          if (typeof state.realtime_available === "boolean")
            setRealtimeAvailable(state.realtime_available);
          if (state.mode === "remote") {
            const label = state.agent_label || "算力节点";
            setHealth(
              state.comfy_available
                ? `${label} 已连接`
                : `${label} 暂不可用 · 离线工具与历史仍可用`,
            );
          } else {
            setHealth(state.comfy_available ? "ComfyUI 已连接" : "ComfyUI 暂不可用 · 已有任务保留");
          }
        })
        .catch((error) => {
          if (live) setHealth(`连接中断 · ${errorText(error)}`);
        });
    };
    refreshHealth();
    document.addEventListener("visibilitychange", refreshHealth);
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", refreshHealth);
    };
  }, [session?.authenticated]);
  async function action(callback: () => Promise<void>) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setMessage("");
    setNotice("");
    try {
      await callback();
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }
  async function sendPending(pending: PendingSubmission, firstAttempt = false) {
    let job: Job;
    try {
      job = await request<Job>(
        pending.payload.workflow === "long_video"
          ? "/long-videos"
          : pending.payload.workflow === "live_avatar"
            ? "/live-avatars"
            : "/jobs",
        csrf,
        {
          method: "POST",
          body: JSON.stringify(pending.payload),
        },
      );
    } catch (error) {
      if (!(error instanceof ApiError) || ![400, 404, 409, 422].includes(error.status)) throw error;
      if (firstAttempt) {
        savePending(null);
        throw error;
      }
      let confirmed: Job | undefined;
      try {
        confirmed = await request<Job>(`/jobs/${pending.id}`);
      } catch (queryError) {
        if (!(queryError instanceof ApiError) || queryError.status !== 404) throw queryError;
      }
      if (!confirmed) {
        savePending(null);
        throw error;
      }
      job = confirmed;
    }
    savePending(null);
    if (
      !["moss", "h3_image", "z_image", "sensenova", "tts", "voice_convert", "music"].includes(
        pending.payload.workflow,
      )
    ) {
      if (
        pending.payload.workflow === "video_head_swap" ||
        pending.payload.workflow === "video_motion_transfer"
      )
        setVideoTarget((current) => (current?.id === pending.payload.target_id ? null : current));
      else setTarget((current) => (current?.id === pending.payload.target_id ? null : current));
      setReference((current) => (current?.id === pending.payload.reference_id ? null : current));
    }
    history.updateJob(job);
    if (job.hidden || history.isHidden(job.id)) {
      setNotice("原作业已删除，请勿重复提交。");
      return;
    }
    setLinkedJob(null);
    history.showLatest();
    setNotice(
      job.status === "waiting"
        ? `任务已加入队列，等待执行${job.queue_position != null ? `（第 ${job.queue_position} 位）` : ""}。锁屏或关闭页面后可回来查看。`
        : "任务已提交，锁屏或关闭页面后可回来查看。",
    );
  }
  async function upload(file: File | undefined, kind: "target" | "reference") {
    if (!file || uploadController.current || busyRef.current || pendingRef.current) return;
    const video = kind === "target" && isVideoTargetWorkflow;
    const report = (text: string) => {
      setMessage(text);
      setUploadFeedback({ kind, text });
    };
    const heic = /\.(heic|heif)$/i.test(file.name) || /^image\/hei[cf]/i.test(file.type);
    const supportedImage =
      !heic &&
      (/^image\/(jpeg|png|webp)$/i.test(file.type) || /\.(jpe?g|png|webp)$/i.test(file.name));
    if (video ? !/\.mp4$/i.test(file.name) : !supportedImage) {
      report(
        video
          ? "请上传 MP4 视频，可整段使用或自由截取。"
          : "请上传 JPEG、PNG 或 WebP 图片；HEIC 请先转换格式。",
      );
      return;
    }
    // Android 相册提供的临时 File 可能在读取 size 后无法上传；图片大小交给后端校验。
    if (video && file.size > 200 * 1024 * 1024) {
      report("视频不能超过 200 MiB，请先压缩视频。");
      return;
    }
    setUploading(kind);
    setUploadFeedback(null);
    setMessage("");
    const controller = new AbortController();
    uploadController.current = controller;
    setUploadProgress(initialUploadProgress);
    try {
      const body = new FormData();
      const extensions: Record<string, string> = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
      };
      const extension = video
        ? "mp4"
        : (extensions[file.type.toLowerCase()] ??
          file.name.match(/\.(jpe?g|png|webp)$/i)?.[1]?.toLowerCase() ??
          "jpg");
      body.append("file", file, `upload.${extension}`);
      const image = await uploadMedia(
        video ? "/video-head-swaps/source" : "/files",
        body,
        csrf,
        controller.signal,
        (progress) => {
          if (uploadController.current === controller) setUploadProgress(progress);
        },
      );
      if (uploadController.current !== controller || controller.signal.aborted) return;
      if (video) setVideoTarget(image);
      else if (kind === "target") setTarget(image);
      else {
        setReference(image);
        setHeadSwapDescription("");
      }
      setUploadFeedback({ kind, text: "上传完成" });
      filesChanged();
    } catch (e) {
      if (uploadController.current === controller)
        report(controller.signal.aborted ? "上传已取消，可以重新选择文件上传。" : errorText(e));
    } finally {
      if (uploadController.current === controller) {
        uploadController.current = null;
        setUploading(null);
      }
    }
  }
  function clearInput(kind: "target" | "reference") {
    if (kind === "target" && isVideoTargetWorkflow) setVideoTarget(null);
    else if (kind === "target") setTarget(null);
    else {
      setReference(null);
      setHeadSwapDescription("");
    }
  }
  const validSeed = seed.trim() === "" || (/^\d+$/.test(seed) && Number(seed) <= 4294967295);
  const validSeconds =
    Number.isInteger(seconds) && seconds >= (isFlashModel(videoModel) ? 5 : 2) && seconds <= 8;
  const ready = isGeneration
    ? Boolean(prompt.trim())
    : workflow === "video_head_swap"
      ? Boolean(
          videoTarget &&
            !videoTarget.deleted &&
            videoTarget.media_type === "video/mp4" &&
            reference &&
            !reference.deleted &&
            reference.media_type !== "video/mp4",
        )
      : workflow === "video_motion_transfer"
        ? Boolean(
            motionTransferCapability?.available === true &&
              videoTarget &&
              !videoTarget.deleted &&
              videoTarget.media_type === "video/mp4" &&
              reference &&
              !reference.deleted &&
              reference.media_type !== "video/mp4",
          )
        : workflow === "qwen"
          ? Boolean(target && reference)
          : Boolean(
              target &&
                prompt.trim() &&
                (workflow !== "i2v" || (validSeconds && (videoModel === "h3" || videoReady))),
            );
  const passwordLength = Array.from(newPassword).length;
  const validNewPassword =
    passwordLength >= 6 && passwordLength <= 128 && newPassword === confirmPassword;
  function imageInput(
    kind: "target" | "reference",
    title: string,
    description: string,
    image: ImageFile | null,
  ) {
    const video = kind === "target" && isVideoTargetWorkflow;
    return (
      <MediaInput
        id={kind}
        label={title}
        media={video ? "video" : "image"}
        description={description}
        value={image}
        previewLabel={video ? "原视频预览" : title}
        accept={video ? "video/mp4,.mp4" : "image/*"}
        disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
        onUpload={(file) => void upload(file, kind)}
        onPick={() => setPicker(kind)}
        onClear={() => clearInput(kind)}
        progress={uploading === kind ? uploadProgress : null}
        onCancel={() => uploadController.current?.abort()}
        feedback={uploadFeedback?.kind === kind ? uploadFeedback.text : undefined}
      >
        {video && (
          <>
            <button
              type="button"
              disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
              onClick={() => setVideoClip({})}
            >
              从本地视频截取
            </button>
            {image && !image.deleted && (
              <button
                type="button"
                disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                onClick={() => setVideoClip({ source: image })}
              >
                截取已选视频
              </button>
            )}
          </>
        )}
      </MediaInput>
    );
  }
  return (
    <div className="shell">
      <header>
        <a href="/" className="brand">
          <span className="brand-mark">✳</span>
          <span>
            小小画室<small>随手想象，慢慢成像</small>
          </span>
        </a>
        <button
          className="icon-button"
          type="button"
          aria-label="切换明暗主题"
          title={theme === "system" ? "跟随系统" : theme === "dark" ? "深色主题" : "浅色主题"}
          onClick={() =>
            setTheme(theme === "dark" ? "light" : theme === "light" ? "system" : "dark")
          }
        >
          {theme === "system" ? "◐" : theme === "dark" ? "☀" : "☾"}
        </button>
      </header>
      {session?.authenticated && <GpuStatus csrf={csrf} />}
      {message && (
        <div role="alert" className="alert">
          {message}
          <button type="button" aria-label="关闭提示" onClick={() => setMessage("")}>
            ×
          </button>
        </div>
      )}
      {notice && (
        <output className="notice submission-feedback" aria-live="polite">
          {notice}
          <button
            type="button"
            className="quiet"
            aria-label="关闭通知"
            onClick={() => setNotice("")}
          >
            ×
          </button>
        </output>
      )}
      {deletionResults.length > 0 && (
        <section className="notice" aria-label="逐项清理结果">
          <strong>清理结果</strong>
          <ul>
            {deletionResults.map((result) => (
              <li key={result.id}>
                {result.name}：{result.deleted ? "已删除" : `未删除 · ${result.error || "请重试"}`}
              </li>
            ))}
          </ul>
          <button type="button" className="quiet" onClick={() => setDeletionResults([])}>
            收起结果
          </button>
        </section>
      )}
      <p>
        <a href="/?tool=video-mp3">手机离线工具 · 视频转 MP3 ↗</a>
        {session?.authenticated && (
          <>
            {" · "}
            <a href="/api/films/bipartisan-v2">两党共识 · 65秒重剪 v2 ↗</a>
            {" · "}
            <a href="/api/films/bipartisan-full">两党共识 · 完整初版 ↗</a>
            {" · "}
            <a href="/api/films/bipartisan">核心样片 ↗</a>
          </>
        )}
      </p>
      {!session ? (
        <main className="panel">
          <h1>连接你的画室</h1>
          <p className="muted">正在恢复会话…</p>
          <button type="button" onClick={() => window.location.reload()}>
            重新连接
          </button>
        </main>
      ) : !session.authenticated ? (
        <main className="panel login">
          <span className="eyebrow">PRIVATE STUDIO</span>
          <h1>灵感，随时开场。</h1>
          <p className="muted">仅首次或更换设备需要输入；登录后可改成好记口令，记住设备30天。</p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void action(async () =>
                setSession(
                  await request<Session>("/login", null, {
                    method: "POST",
                    body: JSON.stringify({ password }),
                  }),
                ),
              );
            }}
          >
            <label htmlFor="password">访问口令</label>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <button type="submit" className="primary" disabled={busy || !password}>
              {busy ? "正在登录…" : "进入画室"}
            </button>
          </form>
        </main>
      ) : (
        <main>
          <div className="intro">
            <span className="eyebrow">YOUR POCKET STUDIO</span>
            <h1>把想象，带在身边。</h1>
            <p className="connection">
              <span /> {health}
            </p>
          </div>
          <nav className="tabs" aria-label="画室导航">
            {(["image", "video", "audio", "music"] as const).map((kind) => (
              <button
                key={kind}
                type="button"
                aria-pressed={view === "studio" && domain === kind}
                onClick={() => {
                  setLinkedJob(null);
                  setView("studio");
                  setDomain(kind);
                  if (kind !== "audio" && kind !== "music" && kind !== domain)
                    setWorkflow(kind === "image" ? generationModel : "i2v");
                }}
              >
                {kind === "image"
                  ? "图片"
                  : kind === "video"
                    ? "视频"
                    : kind === "music"
                      ? "音乐"
                      : "语音"}
              </button>
            ))}
            <button
              type="button"
              aria-pressed={view === "jobs"}
              onClick={() => {
                setLinkedJob(null);
                setView("jobs");
                history.showLatest();
              }}
            >
              全部工作
            </button>
            <button
              type="button"
              aria-pressed={view === "assets"}
              onClick={() => setView("assets")}
            >
              资产库
            </button>
            <button
              type="button"
              aria-pressed={view === "references"}
              onClick={() => setView("references")}
            >
              参考资料
            </button>
            <button
              type="button"
              aria-pressed={view === "models"}
              onClick={() => setView("models")}
            >
              模型服务
            </button>
          </nav>
          {submissionOrigin() === "development" && (
            <output className="notice">
              开发测试模式：本页提交和上传会归入开发测试。
              <button
                type="button"
                onClick={() => {
                  sessionStorage.removeItem("minimax.origin");
                  window.location.reload();
                }}
              >
                退出开发测试模式
              </button>
            </output>
          )}
          {view !== "references" && view !== "assets" && view !== "models" && (
            <label htmlFor="task-origin">
              任务范围
              <select
                id="task-origin"
                value={origin}
                onChange={(event) => {
                  setOrigin(event.target.value as OriginFilter);
                  setLinkedJob(null);
                }}
              >
                <OriginOptions />
              </select>
            </label>
          )}
          {view === "references" && <QuarkLibrary csrf={csrf} />}
          {view === "models" && <ModelServices csrf={csrf} />}
          {view === "assets" && (
            <Assets
              csrf={csrf}
              revision={assetRevision}
              onChanged={assetsChanged}
              onOpenJob={(id) =>
                void action(async () => {
                  const job = await request<Job>(`/jobs/${id}`);
                  history.updateJob(job);
                  setLinkedJob(job);
                  if (
                    job.workflow !== "tts" &&
                    job.workflow !== "voice_convert" &&
                    job.workflow !== "voice_chat"
                  )
                    setWorkflow(job.workflow);
                  if (job.workflow === "i2i") {
                    setEditModel(job.edit_model ?? "qwen");
                    setEditTask(job.edit_task ?? "edit");
                    setAspect(job.aspect ?? "portrait");
                  }
                  setFast(job.fast ?? true);
                  if (job.workflow === "long_video") {
                    setTarget(
                      job.inputs.find((file) => file.id === job.target_id && !file.deleted) ?? null,
                    );
                  }
                  if (job.workflow === "i2v") {
                    setVideoModel(job.video_model ?? "h3");
                    setVideoSteps(
                      isFlashModel(job.video_model ?? "h3") ? (job.video_steps ?? 6) : 6,
                    );
                    setSeconds(job.seconds ?? 5);
                  }
                  setSelfCorrection(job.self_correction ?? false);
                  if (job.workflow === "qwen") setHeadSwapModel(job.edit_model ?? "qwen");
                  if (
                    job.workflow === "moss" ||
                    job.workflow === "h3_image" ||
                    job.workflow === "z_image" ||
                    job.workflow === "sensenova"
                  )
                    setGenerationModel(job.workflow);
                  if (["voice_chat", "tts", "voice_convert"].includes(job.workflow))
                    setAudioView(job.workflow === "voice_chat" ? "call" : "compose");
                  setView("studio");
                  setDomain(
                    job.workflow === "music"
                      ? "music"
                      : job.workflow === "tts" ||
                          job.workflow === "voice_convert" ||
                          job.workflow === "voice_chat"
                        ? "audio"
                        : [
                              "i2v",
                              "video_head_swap",
                              "video_motion_transfer",
                              "lip_sync",
                              "long_video",
                              "live_avatar",
                              "avatar_chat",
                            ].includes(job.workflow)
                          ? "video"
                          : "image",
                  );
                  window.setTimeout(
                    () =>
                      document.getElementById("history")?.scrollIntoView({ behavior: "smooth" }),
                    0,
                  );
                })
              }
            />
          )}
          <div hidden={view !== "studio" && view !== "jobs"}>
            {view === "studio" && pendingSubmission && (
              <section className="notice" aria-label="待确认提交">
                <strong>上次任务提交尚未确认</strong>
                <p>
                  原任务：{workflowNames[pendingSubmission.payload.workflow]}
                  {["i2i", "qwen"].includes(pendingSubmission.payload.workflow)
                    ? ` · ${editModelNames[pendingSubmission.payload.edit_model ?? "qwen"]}`
                    : ""}
                  {pendingSubmission.payload.workflow === "i2v"
                    ? ` · ${pendingSubmission.payload.seconds ?? 5} 秒`
                    : ""}{" "}
                  · {pendingSubmission.payload.prompt || pendingSubmission.id}
                </p>
                <p>
                  已保存原参数和任务编号。刷新不会重新创建；任务列表出现相同编号后会自动确认。修改下方表单也不会改变原任务。
                </p>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void action(() => sendPending(pendingSubmission))}
                >
                  重试原任务
                </button>
              </section>
            )}
            {domain === "audio" && view === "studio" && (
              <section className="panel">
                <label htmlFor="speech-save-format">语音保存格式</label>
                <select
                  id="speech-save-format"
                  value={audioFormat}
                  onChange={(event) => {
                    const format = event.target.value as AudioFormat;
                    setAudioFormat(format);
                    saveAudioFormat(format);
                  }}
                >
                  <option value="mp3">MP3（体积小，默认）</option>
                  <option value="wav">WAV（无损）</option>
                </select>
                <p className="hint">用于之后生成的语音、声音转换和新通话的保存结果。</p>
              </section>
            )}
            {domain === "audio" && view === "studio" && (
              <nav className="tabs" aria-label="语音功能">
                <button
                  type="button"
                  aria-pressed={audioView === "compose"}
                  onClick={() => {
                    setLinkedJob(null);
                    setAudioView("compose");
                  }}
                >
                  语音制作
                </button>
                <button
                  type="button"
                  aria-pressed={audioView === "call"}
                  onClick={() => {
                    setLinkedJob(null);
                    setAudioView("call");
                  }}
                >
                  语音通话
                </button>
                <button
                  type="button"
                  aria-pressed={audioView === "tools"}
                  onClick={() => {
                    setLinkedJob(null);
                    setAudioView("tools");
                  }}
                >
                  音频工具
                </button>
              </nav>
            )}
            {domain === "audio" && view === "studio" && audioView === "tools" && (
              <AudioTools csrf={csrf} onChanged={filesChanged} />
            )}
            {domain === "audio" && view === "studio" && audioView === "call" && (
              <VoiceCall
                audioFormat={audioFormat}
                csrf={csrf}
                resumeJobId={voiceResumeId}
                realtimeAvailable={realtimeAvailable}
                disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                onJob={(job) => {
                  setVoiceResumeId(job.id);
                  history.updateJob(job);
                  if (voiceJobId.current !== job.id) {
                    voiceJobId.current = job.id;
                    setLinkedJob(null);
                    history.showLatest();
                  }
                }}
              />
            )}
            {domain === "audio" && view === "studio" && audioView === "compose" && (
              <AudioComposer
                onWorkflowChange={audioWorkflowChanged}
                csrf={csrf}
                disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                revision={assetRevision}
                onChanged={filesChanged}
                onSubmit={(payload) =>
                  action(async () => {
                    if (pendingRef.current) return;
                    const id = createJobId();
                    const pending = { id, payload: { ...payload, audio_format: audioFormat, id } };
                    savePending(pending);
                    await sendPending(pending, true);
                  })
                }
              />
            )}
            {domain === "music" && view === "studio" && (
              <MusicComposer
                csrf={csrf}
                disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                reuse={musicReuse}
                onReuseApplied={() => setMusicReuse(null)}
                onSubmit={(payload) =>
                  action(async () => {
                    if (pendingRef.current) return;
                    const id = createJobId();
                    const pending = { id, payload: { ...payload, id } };
                    savePending(pending);
                    await sendPending(pending, true);
                  })
                }
              />
            )}
            <section
              hidden={view !== "studio" || domain === "audio" || domain === "music"}
              className="panel composer"
              aria-label="创建作品"
            >
              <div className="tabs">
                {(
                  (domain === "video"
                    ? [
                        "i2v",
                        "video_head_swap",
                        "video_motion_transfer",
                        "lip_sync",
                        "long_video",
                        "live_avatar",
                        "avatar_chat",
                      ]
                    : ["moss", "i2i"]) as Workflow[]
                ).map((kind) => (
                  <button
                    key={kind}
                    type="button"
                    aria-pressed={
                      kind === "moss"
                        ? isGeneration
                        : kind === "i2i"
                          ? workflow === "i2i" || workflow === "qwen"
                          : workflow === kind
                    }
                    disabled={busy || Boolean(uploading)}
                    onClick={() => {
                      setLinkedJob(null);
                      setWorkflow(
                        kind === "moss"
                          ? generationModel
                          : kind === "i2i" && workflow === "qwen"
                            ? "qwen"
                            : kind,
                      );
                    }}
                  >
                    {kind === "moss" ? "图片生图" : workflowNames[kind]}
                  </button>
                ))}
              </div>
              {domain === "image" && (workflow === "i2i" || workflow === "qwen") && (
                <nav className="tabs edit-task-tabs" aria-label="图片编辑任务">
                  {(
                    [
                      ["head_swap", "换头"],
                      ["identity", "人脸参考"],
                      ["edit", "自定义编辑"],
                    ] as const
                  ).map(([task, label]) => (
                    <button
                      key={task}
                      type="button"
                      aria-pressed={
                        task === "head_swap"
                          ? workflow === "qwen"
                          : workflow === "i2i" && editTask === task
                      }
                      disabled={busy || Boolean(uploading)}
                      onClick={() => {
                        setLinkedJob(null);
                        if (task === "head_swap") setWorkflow("qwen");
                        else {
                          setWorkflow("i2i");
                          setEditTask(task);
                        }
                      }}
                    >
                      {label}
                    </button>
                  ))}
                </nav>
              )}
              {workflow === "avatar_chat" ? (
                <ChatComposer
                  csrf={csrf}
                  image={target}
                  realtimeAvailable={realtimeAvailable}
                  imageInput={imageInput(
                    "target",
                    "对话人物图片",
                    "清晰单人人像，等比留边为方形",
                    target,
                  )}
                  disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                  onSubmit={(payload) =>
                    action(async () => {
                      if (pendingRef.current) return;
                      const id = createJobId();
                      const pending = { id, payload: { ...payload, id } };
                      savePending(pending);
                      await sendPending(pending, true);
                    })
                  }
                />
              ) : workflow === "live_avatar" ? (
                <LiveAvatarComposer
                  csrf={csrf}
                  disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                  image={target}
                  imageInput={imageInput(
                    "target",
                    "口播人物图片",
                    "清晰单人人像，等比留边为方形",
                    target,
                  )}
                  onSubmit={(payload) =>
                    action(async () => {
                      if (pendingRef.current) return;
                      const id = createJobId();
                      const pending = { id, payload: { ...payload, id } };
                      savePending(pending);
                      await sendPending(pending, true);
                    })
                  }
                />
              ) : workflow === "long_video" ? (
                <LongVideoComposer
                  initialJob={linkedJob?.workflow === "long_video" ? linkedJob : null}
                  csrf={csrf}
                  disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                  image={target}
                  imageInput={imageInput(
                    "target",
                    "长视频首帧",
                    "所有分段的初始人物与场景",
                    target,
                  )}
                  onSubmit={(payload) =>
                    action(async () => {
                      if (pendingRef.current) return;
                      const id = createJobId();
                      const pending = { id, payload: { ...payload, id } };
                      savePending(pending);
                      await sendPending(pending, true);
                    })
                  }
                />
              ) : workflow === "lip_sync" ? (
                <LipSyncComposer
                  csrf={csrf}
                  disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                  image={target}
                  audio={lipAudio}
                  onImageChange={setTarget}
                  onAudioChange={setLipAudio}
                  revision={assetRevision}
                  onChanged={filesChanged}
                  onSubmit={(payload) =>
                    action(async () => {
                      if (pendingRef.current) return;
                      const id = createJobId();
                      const pending = { id, payload: { ...payload, id } };
                      savePending(pending);
                      await sendPending(pending, true);
                    })
                  }
                />
              ) : (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!ready || !validSeed || uploading || pendingRef.current) return;
                    void action(async () => {
                      if (pendingRef.current) return;
                      const id = createJobId();
                      const pending: PendingSubmission = {
                        id,
                        payload: {
                          id,
                          workflow,
                          prompt:
                            workflow === "video_head_swap"
                              ? headSwapDescription.trim()
                              : workflow === "video_motion_transfer"
                                ? motionTransferPrompt.trim()
                                : workflow === "qwen"
                                  ? ""
                                  : prompt.trim(),
                          aspect,
                          seed: seed ? Number(seed) : null,
                          target_id: isVideoTargetWorkflow
                            ? (videoTarget?.id ?? null)
                            : !isGeneration
                              ? (target?.id ?? null)
                              : null,
                          reference_id:
                            workflow === "qwen" ||
                            isVideoTargetWorkflow ||
                            (workflow === "i2i" && editTask === "edit")
                              ? (reference?.id ?? null)
                              : null,
                          fast:
                            isVideoTargetWorkflow ||
                            workflow === "h3_image" ||
                            (workflow === "i2i" &&
                              editModel !== "qwen" &&
                              editModel !== "sensenova") ||
                            (workflow === "qwen" && headSwapModel !== "qwen")
                              ? false
                              : fast,
                          ...(isSenseNova ? { self_correction: selfCorrection } : {}),
                          ...(workflow === "i2i" ? { edit_task: editTask } : {}),
                          ...(workflow === "i2i" && editModel !== "qwen"
                            ? { edit_model: editModel }
                            : workflow === "qwen" && headSwapModel !== "qwen"
                              ? { edit_model: headSwapModel }
                              : {}),
                          ...(workflow === "i2v"
                            ? {
                                seconds,
                                video_model: videoModel,
                                ...(isFlashModel(videoModel) ? { video_steps: videoSteps } : {}),
                              }
                            : {}),
                        },
                      };
                      savePending(pending);
                      await sendPending(pending, true);
                    });
                  }}
                >
                  {isGeneration ? (
                    <>
                      <label htmlFor="generation-model">生图模型</label>
                      <select
                        id="generation-model"
                        value={generationModel}
                        onChange={(event) => {
                          const model = event.target.value as typeof generationModel;
                          setGenerationModel(model);
                          setWorkflow(model);
                          setLinkedJob(null);
                        }}
                      >
                        <option value="moss">MOSS</option>
                        <option value="h3_image">H3-Image</option>
                        <option value="z_image">Z-Image-Turbo</option>
                        <option value="sensenova">SenseNova U1.6</option>
                      </select>
                      {workflow === "z_image" && (
                        <p className="hint">Z-Image-Turbo · 8 步快速生图</p>
                      )}
                      {workflow === "h3_image" && (
                        <p className="hint">
                          H3-Image 实验入口 · 约4MP，生成较慢；可使用「优化 Prompt」整理描述。
                        </p>
                      )}
                      <label htmlFor="prompt">画面描述</label>
                      <textarea
                        id="prompt"
                        rows={4}
                        value={prompt}
                        placeholder="例如：雨后山间的小木屋，暖色灯光，胶片质感…"
                        onChange={(e) => {
                          setPrompt(e.target.value);
                        }}
                        required
                      />
                      <PromptOptimizer
                        id="prompt"
                        label="画面描述"
                        value={prompt}
                        onChange={setPrompt}
                        task="image"
                        model={workflow}
                        csrf={csrf}
                        parameters={{ aspect }}
                        disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                      />
                      <label htmlFor="aspect">画面比例</label>
                      <select
                        id="aspect"
                        value={aspect}
                        onChange={(e) => {
                          setAspect(e.target.value);
                        }}
                      >
                        {imageAspects.map(({ value, label }) => (
                          <option key={value} value={value}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </>
                  ) : workflow === "video_motion_transfer" ? (
                    <>
                      <p className="workflow-note">
                        把原视频中的全身动作与表情迁移到参考角色上（Wan-Animate-2 本地生成，支持
                        1～60 秒；超过 3.4 秒将自动分段续接并保留原音轨）。
                      </p>
                      {(motionTransferCapError ||
                        (motionTransferCapability && !motionTransferCapability.available)) && (
                        <output className="hint">
                          {motionTransferCapError ||
                            motionTransferCapability?.reason ||
                            "动作迁移后端尚未准备就绪。"}{" "}
                          <button
                            type="button"
                            className="quiet"
                            onClick={() => setMotionTransferCapRev((value) => value + 1)}
                          >
                            刷新状态
                          </button>
                        </output>
                      )}
                      <div className="uploads">
                        {imageInput(
                          "target",
                          "动作原视频",
                          "MP4 · 1～60 秒（超过 3.4 秒自动分段续接，也支持截取片段）",
                          videoTarget,
                        )}
                        {imageInput(
                          "reference",
                          "角色图片",
                          "人物正面照或全身/半身角色图",
                          reference,
                        )}
                      </div>
                      <p className="hint">
                        原视频可有声或无声，输出保留原音轨并自动对齐 24fps 帧率与显存安全分辨率。
                      </p>
                    </>
                  ) : workflow === "video_head_swap" ? (
                    <>
                      <p className="workflow-note">
                        替换整颗头部，保留身体动作、场景和原音轨。超过 8
                        秒自动分段处理，完成后合并为完整视频。
                      </p>
                      <div className="uploads">
                        {imageInput(
                          "target",
                          "原视频",
                          "MP4 · 整段处理或自由截取 · 上传最大 200 MiB",
                          videoTarget,
                        )}
                        {imageInput("reference", "参考人像", "脸部、头发与人物外貌", reference)}
                      </div>
                      <p className="hint">
                        原视频可有声或无声。各段使用同一参考人像，段落交界可能存在外貌变化。参考图支持
                        JPEG、PNG、WebP，最大 20 MB。生成式换头可能改变画面细节。
                      </p>
                    </>
                  ) : workflow === "qwen" ? (
                    <>
                      <label htmlFor="head-swap-model">换头模型</label>
                      <select
                        id="head-swap-model"
                        value={headSwapModel}
                        onChange={(event) =>
                          setHeadSwapModel(event.target.value as typeof headSwapModel)
                        }
                      >
                        <option value="qwen">千问</option>
                        <option value="moss">MOSS</option>
                        <option value="h3_image">H3-Image</option>
                      </select>
                      {headSwapModel === "moss" && (
                        <p className="hint">
                          MOSS · 双图换头实验档，可能同时改变人物身份、衣服与背景。
                        </p>
                      )}
                      {headSwapModel === "h3_image" && (
                        <p className="hint">
                          H3-Image · 双图换头，约4MP，生成较慢；可能出现身份变化或重影。
                        </p>
                      )}
                      <p className="workflow-note">
                        保留底图的动作和场景，使用参考图中的人物身份。
                      </p>
                      <div className="uploads">
                        {imageInput("target", "底图", "身体、动作与场景", target)}
                        {imageInput("reference", "身份参考", "脸部与头发", reference)}
                      </div>
                      <p className="hint">
                        支持 JPEG、PNG、WebP，最大 20 MB。HEIC 请先转成 JPEG。上传后最长边缩至
                        1024，保留原始比例，并移除照片元信息。生成式换头可能改变底图细节。
                      </p>
                    </>
                  ) : (
                    <>
                      <p className="workflow-note">
                        {workflow === "i2i"
                          ? editTask === "identity"
                            ? "参考人物身份，重新生成你描述的画面。"
                            : "用文字编辑图片，生成式编辑可能改变原图细节。"
                          : "让图片动起来，描述动作、镜头和声音。视频包含原生音轨。"}
                      </p>
                      {workflow === "i2i" && (
                        <>
                          {editTask === "identity" && (
                            <>
                              <p className="hint">
                                照片只提供人物身份，服装、动作和场景由描述决定。建议使用清晰的单人照片；相似度需逐张确认。
                              </p>
                              <label htmlFor="identity-aspect">新画面比例</label>
                              <select
                                id="identity-aspect"
                                value={aspect}
                                onChange={(event) => setAspect(event.target.value)}
                              >
                                {imageAspects.map(({ value, label }) => (
                                  <option key={value} value={value}>
                                    {label}
                                  </option>
                                ))}
                              </select>
                            </>
                          )}
                          <label htmlFor="edit-model">编辑模型</label>
                          <select
                            id="edit-model"
                            value={editModel}
                            onChange={(event) => setEditModel(event.target.value as EditModel)}
                          >
                            <option value="qwen">千问</option>
                            <option value="moss">MOSS</option>
                            <option value="h3_image">H3-Image</option>
                            <option value="sensenova">SenseNova U1.6</option>
                          </select>
                          {editModel === "moss" && <p className="hint">MOSS 图片编辑 · 质量档</p>}
                          {editModel === "h3_image" && (
                            <p className="hint">
                              H3-Image 实验入口 · 约4MP，支持双图参考；可使用「优化
                              Prompt」整理描述。
                            </p>
                          )}
                        </>
                      )}
                      {imageInput(
                        "target",
                        workflow === "i2i" && editTask === "identity" ? "人物照片" : "输入图片",
                        workflow === "i2v"
                          ? "视频的第一帧"
                          : editTask === "identity"
                            ? "提供面部身份，重新生成画面"
                            : "需要编辑的图片",
                        target,
                      )}
                      {workflow === "i2i" &&
                        editTask === "edit" &&
                        imageInput(
                          "reference",
                          "参考图片（可选）",
                          "提供衣服、人物或场景；指令中用图1、图2区分",
                          reference,
                        )}
                      <p className="hint">
                        支持 JPEG、PNG、WebP，最大 20 MB。HEIC 请先转成 JPEG。输入图片最长边限制为
                        1024。
                        {workflow === "i2v"
                          ? "视频尺寸对齐可能轻微改变比例。"
                          : editTask === "identity"
                            ? "生成画幅遵循新画面比例。"
                            : "生成画幅遵循输入图片比例。"}
                      </p>
                      <label htmlFor="prompt">
                        {workflow === "i2i"
                          ? editTask === "identity"
                            ? "新画面描述"
                            : "编辑指令"
                          : "动作、镜头与声音描述"}
                      </label>
                      <textarea
                        id="prompt"
                        rows={4}
                        required
                        value={prompt}
                        onChange={(e) => setPrompt(e.target.value)}
                        placeholder={
                          workflow === "i2i"
                            ? editTask === "identity"
                              ? "例如：人物穿米白色针织衫，坐在窗边咖啡馆，半身构图，完整头部入镜，自然微笑，柔和侧光。"
                              : "例如：把背景改成雨后的山林，保留人物动作…"
                            : "例如：镜头缓慢推进，树叶随风摆动，传来鸟鸣…"
                        }
                      />
                      {workflow === "i2v" && (
                        <PromptOptimizer
                          id="prompt"
                          label="视频描述"
                          value={prompt}
                          onChange={setPrompt}
                          task="video"
                          model="h3"
                          csrf={csrf}
                          parameters={{ seconds }}
                          disabled={
                            busy || Boolean(uploading) || Boolean(pendingSubmission) || !target
                          }
                          images={target ? [target] : []}
                        />
                      )}
                      {workflow === "i2i" && (
                        <PromptOptimizer
                          id="prompt"
                          label={editTask === "identity" ? "新画面描述" : "编辑指令"}
                          contextKey={editTask}
                          parameters={editTask === "identity" ? { aspect } : {}}
                          value={prompt}
                          onChange={setPrompt}
                          task="edit"
                          model={editModel}
                          csrf={csrf}
                          disabled={
                            busy || Boolean(uploading) || Boolean(pendingSubmission) || !target
                          }
                          images={
                            target
                              ? [target, ...(editTask === "edit" && reference ? [reference] : [])]
                              : []
                          }
                        />
                      )}
                      {workflow === "i2v" && (
                        <>
                          <VideoOptions
                            model={videoModel}
                            steps={videoSteps}
                            onSteps={setVideoSteps}
                            onReady={setVideoReady}
                            onModel={(model) => {
                              setVideoModel(model);
                              setVideoReady(false);
                              if (isFlashModel(model) && seconds < 5) setSeconds(5);
                              setLinkedJob(null);
                            }}
                          />
                          <label htmlFor="seconds">视频长度</label>
                          <select
                            id="seconds"
                            value={seconds}
                            onChange={(e) => setSeconds(Number(e.target.value))}
                          >
                            {(isFlashModel(videoModel) ? [5, 6, 7, 8] : [2, 3, 4, 5, 6, 7, 8]).map(
                              (value) => (
                                <option key={value} value={value}>
                                  {value} 秒
                                </option>
                              ),
                            )}
                          </select>
                          {!validSeconds && (
                            <p className="error-text">请选择该模型支持的整数时长。</p>
                          )}
                        </>
                      )}
                    </>
                  )}
                  <details>
                    <summary>高级设置</summary>
                    {workflow === "video_head_swap" && (
                      <>
                        <label htmlFor="head-swap-description">外貌补充（可选）</label>
                        <p className="hint">
                          默认直接使用参考图，无需填写外貌文字。更换参考图会清空此项。
                        </p>
                        <textarea
                          id="head-swap-description"
                          rows={4}
                          value={headSwapDescription}
                          onChange={(e) => setHeadSwapDescription(e.target.value)}
                          placeholder="仅在需要额外外貌约束时填写"
                        />
                      </>
                    )}
                    {workflow === "video_motion_transfer" && (
                      <>
                        <label htmlFor="motion-transfer-prompt">场景与人物补充（可选）</label>
                        <p className="hint">留空将使用内置动作迁移默认描述，无需手动编写提示词。</p>
                        <textarea
                          id="motion-transfer-prompt"
                          rows={3}
                          value={motionTransferPrompt}
                          onChange={(e) => setMotionTransferPrompt(e.target.value)}
                          placeholder="例如：舞台追光背景，人物穿着参考图服装"
                        />
                      </>
                    )}
                    <label htmlFor="seed">Seed（留空则随机）</label>
                    <input
                      id="seed"
                      inputMode="numeric"
                      value={seed}
                      onChange={(e) => {
                        setSeed(e.target.value);
                      }}
                      placeholder="每次一点新惊喜"
                    />
                    {!validSeed && <p className="error-text">请输入 0 到 4294967295 的整数。</p>}
                    {isSenseNova && (
                      <label className="check" htmlFor="sensenova-fast">
                        <input
                          id="sensenova-fast"
                          type="checkbox"
                          checked={fast}
                          onChange={(event) => setFast(event.target.checked)}
                        />
                        快速模式 · 8 步（关闭后为 50 步）
                      </label>
                    )}
                    {((workflow === "qwen" && headSwapModel === "qwen") ||
                      (workflow === "i2i" && editModel === "qwen")) && (
                      <label className="check" htmlFor="fast">
                        <input
                          id="fast"
                          type="checkbox"
                          checked={fast}
                          onChange={(e) => {
                            setFast(e.target.checked);
                          }}
                        />
                        快速模式 · Lightning 4 步（关闭后为 {workflow === "qwen" ? 20 : 40} 步慢档）
                      </label>
                    )}
                  </details>
                  {isSenseNova && (
                    <label className="check" htmlFor="self-correction">
                      <input
                        id="self-correction"
                        type="checkbox"
                        checked={selfCorrection}
                        onChange={(event) => setSelfCorrection(event.target.checked)}
                      />
                      自修正 · 检查图片后最多重画一次，会增加耗时，结果不保证改善
                    </label>
                  )}
                  <button
                    type="submit"
                    className="primary generate"
                    disabled={
                      busy ||
                      Boolean(uploading) ||
                      !ready ||
                      !validSeed ||
                      Boolean(pendingSubmission)
                    }
                  >
                    {busy ? "正在处理…" : submitNames[workflow]}
                    <span aria-hidden="true">↗</span>
                  </button>
                </form>
              )}
            </section>
            <section className="history" id="history" aria-label={historyLabel}>
              <div className="section-heading">
                <h2>
                  {historyLabel} <span>{history.total.toString().padStart(2, "0")}</span>
                </h2>
                <button
                  type="button"
                  className="quiet"
                  disabled={history.loading}
                  onClick={() => {
                    setLinkedJob(null);
                    history.showLatest();
                  }}
                >
                  刷新最新记录
                </button>
              </div>
              {view !== "jobs" && (
                <button
                  type="button"
                  className="quiet"
                  onClick={() => {
                    setLinkedJob(null);
                    setView("jobs");
                    history.showLatest();
                  }}
                >
                  查看全部工作 →
                </button>
              )}
              {history.error && (
                <p role="alert">
                  {history.error}{" "}
                  <button type="button" onClick={history.refresh}>
                    重试
                  </button>
                </p>
              )}
              {history.hasNew && <p className="hint">有任务更新，可刷新查看最新记录。</p>}
              <div className="batch-actions">
                <button
                  type="button"
                  disabled={busy || history.loading || !selectedJobs.length}
                  onClick={() => void moveJobs("development")}
                >
                  移到开发测试
                </button>
                <button
                  type="button"
                  disabled={busy || history.loading || !selectedJobs.length}
                  onClick={() => void moveJobs("user")}
                >
                  移到我的任务
                </button>
                <button
                  type="button"
                  disabled={busy || history.loading || !jobs.length}
                  onClick={() => setSelectedJobs(jobs.map((job) => job.id))}
                >
                  全选当前页作业
                </button>
                <button
                  type="button"
                  disabled={busy || !selectedJobs.length}
                  onClick={() => setSelectedJobs([])}
                >
                  取消选择
                </button>
                <button
                  type="button"
                  className="danger"
                  disabled={busy || history.loading || !selectedJobs.length}
                  onClick={() => void removeJobs(selectedJobs, true)}
                >
                  删除所选作业（{selectedJobs.length}）
                </button>
              </div>
              {originResults.length > 0 && (
                <section className="notice" aria-label="任务分类结果">
                  <ul>
                    {originResults.map((item) => (
                      <li key={item.id}>
                        {item.id}：
                        {item.status === "changed"
                          ? "分类已更新"
                          : `未更新 · ${item.error || "请重试"}`}
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {jobResults.length > 0 && (
                <section className="notice" aria-label="作业删除结果">
                  <ul>
                    {jobResults.map((item) => (
                      <li key={item.id}>
                        {item.id}：
                        {item.deleted
                          ? item.pending
                            ? "已移除，输出待自动清理（生成结束或确认失联后执行，不会取消生成）"
                            : "已删除，生成输出已清理"
                          : `未删除 · ${item.error || "输出清理失败，请重试"}`}
                        {(item.file_results ?? []).length > 0 && (
                          <ul>
                            {item.file_results.map((file) => (
                              <li key={file.id}>
                                {file.id}：
                                {file.deleted
                                  ? "输出已删除"
                                  : `输出未删除 · ${file.error || "请重试"}`}
                              </li>
                            ))}
                          </ul>
                        )}
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {history.loading && <output>正在加载历史…</output>}
              {linkedJob && (
                <button type="button" onClick={() => setLinkedJob(null)}>
                  返回历史列表
                </button>
              )}
              {!jobs.length && !history.loading ? (
                <div className="empty">
                  <span>✧</span>
                  <p>{historyWorkflow ? "这个功能还没有历史工作。" : "还没有历史工作。"}</p>
                  <small>任务会保存在电脑上，随时回来继续。</small>
                </div>
              ) : (
                jobs.map((job) => (
                  <article className="panel job" key={job.id}>
                    <p className="eyebrow">
                      {job.origin === "development" ? "开发测试" : "我的任务"}
                    </p>
                    <label className="check" htmlFor={`select-job-${job.id}`}>
                      <input
                        id={`select-job-${job.id}`}
                        type="checkbox"
                        aria-label={`勾选作业 ${job.id}`}
                        disabled={busy}
                        checked={selectedJobs.includes(job.id)}
                        onChange={(event) =>
                          setSelectedJobs((old) =>
                            event.target.checked
                              ? [...old, job.id]
                              : old.filter((id) => id !== job.id),
                          )
                        }
                      />
                      选择作业
                    </label>
                    <div className="job-heading">
                      <span>
                        {workflowNames[job.workflow]}
                        {["i2i", "qwen"].includes(job.workflow)
                          ? ` · ${editModelNames[job.edit_model ?? "qwen"]}${job.edit_task === "identity" ? " · 人物身份参考" : ""}`
                          : ""}
                        {job.workflow === "lip_sync"
                          ? ` · ${job.lip_sync_model === "h3" ? "MiniMax H3" : "SoulX Pro"}`
                          : ""}
                        {job.workflow === "i2v" ? ` · ${job.seconds ?? 5} 秒` : ""}
                        {["i2v", "long_video"].includes(job.workflow)
                          ? ` · ${videoModelNames[job.video_model ?? "h3"]} · ${job.video_steps ?? 20}步`
                          : ""}
                      </span>
                      <span className={`status ${activeStatuses.has(job.status) ? "active" : ""}`}>
                        {job.workflow === "voice_chat" && activeStatuses.has(job.status)
                          ? job.voice_state === "paused"
                            ? "已暂停，可继续"
                            : job.voice_state === "releasing"
                              ? "正在释放模型"
                              : "通话中"
                          : job.workflow === "live_avatar" && job.live_phase === "stopped"
                            ? "已停止"
                            : statusNames[job.status]}
                      </span>
                    </div>
                    {job.status === "waiting" && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void action(async () => {
                            const updated = await request<Job>(
                              `/jobs/${encodeURIComponent(job.id)}/cancel`,
                              csrf,
                              { method: "POST", body: "{}" },
                            );
                            history.updateJob(updated);
                            setNotice("已取消等待任务。");
                          })
                        }
                      >
                        取消等待
                      </button>
                    )}
                    {job.workflow === "live_avatar" && (
                      <LiveAvatarPlayer
                        job={job}
                        disabled={busy}
                        onStop={() =>
                          void action(async () => {
                            const updated = await request<Job>(
                              `/live-avatars/${job.id}/stop`,
                              csrf,
                              { method: "POST", body: "{}" },
                            );
                            history.updateJob(updated);
                          })
                        }
                      />
                    )}
                    {job.workflow === "avatar_chat" && <ChatPanel job={job} csrf={csrf} />}
                    {job.workflow === "voice_chat" && (
                      <VoiceCallHistory
                        job={job}
                        onResume={(saved) => {
                          setVoiceResumeId(saved.id);
                          setLinkedJob(null);
                          setDomain("audio");
                          setView("studio");
                          setAudioView("call");
                          window.scrollTo({ top: 0 });
                        }}
                        onRelease={(saved) => {
                          void action(async () => {
                            const updated = await request<Job>(
                              `/voice-calls/${encodeURIComponent(saved.id)}/end`,
                              csrf,
                              { method: "POST", body: "{}" },
                            );
                            history.updateJob(updated);
                          });
                        }}
                      />
                    )}
                    {(job.workflow === "video_head_swap" ||
                      job.workflow === "video_motion_transfer") &&
                      job.status !== "waiting" &&
                      job.status !== "cancelled" &&
                      Boolean(job.segments?.length) && (
                        <VideoHeadSwapControls
                          job={job}
                          disabled={busy}
                          label={
                            job.workflow === "video_motion_transfer"
                              ? "动作迁移分段进度"
                              : "换头分段进度"
                          }
                          onAction={(kind) =>
                            action(async () => {
                              const endpoint =
                                job.workflow === "video_motion_transfer"
                                  ? "video-motion-transfers"
                                  : "video-head-swaps";
                              const updated = await request<Job>(
                                `/${endpoint}/${encodeURIComponent(job.id)}/action`,
                                csrf,
                                { method: "POST", body: JSON.stringify({ action: kind }) },
                              );
                              history.updateJob(updated);
                            })
                          }
                        />
                      )}
                    {job.workflow === "long_video" &&
                      job.status !== "waiting" &&
                      job.status !== "cancelled" && (
                        <LongVideoControls
                          job={job}
                          disabled={busy}
                          onAction={(kind, index) =>
                            action(async () => {
                              const updated = await request<Job>(
                                `/long-videos/${job.id}/action`,
                                csrf,
                                { method: "POST", body: JSON.stringify({ action: kind, index }) },
                              );
                              history.updateJob(updated);
                            })
                          }
                        />
                      )}
                    {(job.workflow === "tts" || job.workflow === "voice_convert") && (
                      <div className="audio-comparison">
                        {job.inputs
                          .filter((file) => !file.deleted && isAudio(file))
                          .map((file) => {
                            const source =
                              job.workflow === "voice_convert" && file.id === job.target_id;
                            const reference = file.id === job.reference_id;
                            const label =
                              source && reference
                                ? "原录音与目标参考音"
                                : source
                                  ? "原录音"
                                  : reference
                                    ? "目标参考音"
                                    : "输入音频";
                            return (
                              <div key={file.id}>
                                <p>
                                  {label} · {file.name}
                                </p>
                                <AudioPlayer id={file.id} label={`${label}对照`} />
                              </div>
                            );
                          })}
                      </div>
                    )}
                    {job.outputs
                      .filter(
                        (file) =>
                          !file.deleted &&
                          job.workflow !== "avatar_chat" &&
                          job.workflow !== "voice_chat" &&
                          (job.workflow !== "live_avatar" || file.id === job.final_id),
                      )
                      .sort(
                        (left, right) =>
                          Number(right.id === job.final_id) - Number(left.id === job.final_id),
                      )
                      .map((file) => (
                        <div className="result" key={file.id}>
                          <p className="hint" style={{ overflowWrap: "anywhere" }}>
                            {file.name}
                          </p>
                          {[
                            "long_video",
                            "live_avatar",
                            "video_head_swap",
                            "video_motion_transfer",
                          ].includes(job.workflow) &&
                            file.id === job.final_id && (
                              <p className="hint">
                                合并成片 ·{" "}
                                {job.seconds != null ? Number(job.seconds.toFixed(1)) : job.seconds}{" "}
                                秒
                              </p>
                            )}
                          {isAudio(file) ? (
                            <>
                              <AudioPlayer id={file.id} label="生成音频" />
                              {job.workflow === "music" && file.duration != null && (
                                <p className="hint">实际时长 {file.duration.toFixed(1)} 秒</p>
                              )}
                            </>
                          ) : file.media_type === "video/mp4" ? (
                            <>
                              {/* biome-ignore lint/a11y/useMediaCaption: 生成视频尚无可用的字幕转录，不能伪造字幕轨道。 */}
                              <video
                                src={`/api/files/${file.id}`}
                                controls
                                playsInline
                                preload="metadata"
                                aria-label={job.prompt || "生成视频"}
                              />
                              {file.duration != null && (
                                <p className="hint">成片时长 {file.duration} 秒</p>
                              )}
                            </>
                          ) : (
                            <a href={`/api/files/${file.id}`} target="_blank" rel="noreferrer">
                              <img
                                loading="lazy"
                                src={`/api/files/${file.id}`}
                                alt={job.prompt || "千问换头结果"}
                              />
                            </a>
                          )}
                          <div className="result-actions">
                            <a
                              className="button"
                              href={`/api/files/${file.id}?download=true`}
                              download
                            >
                              {isAudio(file)
                                ? "下载音频 ↓"
                                : file.media_type === "video/mp4"
                                  ? "下载视频 ↓"
                                  : "下载图片 ↓"}
                            </a>
                            <a
                              className="button quiet"
                              href={`/api/files/${file.id}`}
                              target="_blank"
                              rel="noreferrer"
                            >
                              {isAudio(file)
                                ? "打开音频 ↗"
                                : file.media_type === "video/mp4"
                                  ? "打开视频 ↗"
                                  : "打开原图 ↗"}
                            </a>
                          </div>
                          {file.media_type === "video/mp4" &&
                            (
                              [
                                [
                                  "video_head_swap",
                                  "用于视频换头 →",
                                  "已设为换头原视频，请选择参考人像并填写外貌特征。",
                                ],
                                [
                                  "video_motion_transfer",
                                  "用于动作迁移 →",
                                  "已设为动作原视频，请选择角色图片（支持 1～60 秒，超长可截取）。",
                                ],
                              ] as const
                            ).map(([targetWorkflow, buttonLabel, noticeText]) => (
                              <button
                                key={targetWorkflow}
                                type="button"
                                className="reuse"
                                disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                                onClick={() =>
                                  void action(async () => {
                                    const video = await request<ImageFile>(
                                      `/files/${file.id}/reuse?media_type=video`,
                                      csrf,
                                      { method: "POST" },
                                    );
                                    setVideoTarget(video);
                                    setLinkedJob(null);
                                    setView("studio");
                                    setWorkflow(targetWorkflow);
                                    setDomain("video");
                                    setPrompt("");
                                    setNotice(noticeText);
                                    window.scrollTo({ top: 0, behavior: "smooth" });
                                  })
                                }
                              >
                                {buttonLabel}
                              </button>
                            ))}
                          {isAudio(file) && (
                            <button
                              type="button"
                              className="reuse"
                              disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                              onClick={() => {
                                setLipAudio(file);
                                setLinkedJob(null);
                                setView("studio");
                                setWorkflow("lip_sync");
                                setDomain("video");
                                setNotice("已选为源语音，请选择人物图片。");
                                window.scrollTo({ top: 0, behavior: "smooth" });
                              }}
                            >
                              用于语音驱动人像 →
                            </button>
                          )}
                          {!isAudio(file) &&
                            file.media_type !== "video/mp4" &&
                            (["i2i", "i2v", "lip_sync", "qwen"] as Workflow[]).map((kind) => (
                              <button
                                key={kind}
                                type="button"
                                className="reuse"
                                disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                                onClick={() =>
                                  void action(async () => {
                                    const image = await request<ImageFile>(
                                      `/files/${file.id}/reuse`,
                                      csrf,
                                      { method: "POST" },
                                    );
                                    setTarget(image);
                                    setLinkedJob(null);
                                    setView("studio");
                                    setWorkflow(kind);
                                    setDomain(
                                      kind === "i2v" || kind === "lip_sync" ? "video" : "image",
                                    );
                                    setPrompt("");
                                    setNotice(
                                      kind === "qwen"
                                        ? "已设为换头底图，请上传身份参考。"
                                        : kind === "i2i"
                                          ? "已设为编辑图片，请填写编辑指令。"
                                          : kind === "lip_sync"
                                            ? "已选为人物图片，请选择源语音。"
                                            : "已设为视频首图，请描述动作、镜头与声音。",
                                    );
                                    window.scrollTo({ top: 0, behavior: "smooth" });
                                  })
                                }
                              >
                                {kind === "qwen"
                                  ? "用这张图换头 →"
                                  : kind === "i2i"
                                    ? "用于图片编辑 →"
                                    : kind === "lip_sync"
                                      ? "用于语音驱动人像 →"
                                      : "用于生成视频 →"}
                              </button>
                            ))}
                        </div>
                      ))}
                    {job.outputs.some((file) => file.deleted) && (
                      <p className="hint">部分作品图片或视频已删除，其余结果仍可查看。</p>
                    )}
                    <JobProgress job={job} />
                    {job.prompt && <p className="job-prompt">{job.prompt}</p>}
                    {job.workflow === "music" && (
                      <>
                        <p className="hint">
                          {job.music_model} · {job.music_precision} ·{" "}
                          {job.music_mode === "instrumental" ? "纯音乐" : "歌曲"} · 最长
                          {job.music_seconds}秒
                          {(!job.music_engine || job.music_engine === "ace") &&
                            ` · ${job.bpm} BPM · ${job.music_key} · ${job.music_timesignature === "6" ? "6/8" : `${job.music_timesignature}/4`}`}
                        </p>
                        {job.lyrics && (
                          <details>
                            <summary>查看歌词</summary>
                            <p className="music-lyrics">{job.lyrics}</p>
                          </details>
                        )}
                        <button
                          type="button"
                          className="quiet"
                          onClick={() => {
                            setMusicReuse({ ...job });
                            setDomain("music");
                            setView("studio");
                            window.scrollTo({ top: 0, behavior: "smooth" });
                          }}
                        >
                          复用音乐参数
                        </button>
                      </>
                    )}
                    {job.workflow === "i2i" && job.edit_task === "identity" && (
                      <button
                        type="button"
                        className="quiet"
                        disabled={busy || Boolean(uploading) || Boolean(pendingSubmission)}
                        onClick={() => {
                          setWorkflow(job.workflow);
                          setEditTask(job.edit_task ?? "edit");
                          setEditModel(job.edit_model ?? "qwen");
                          setPrompt(job.prompt);
                          setAspect(job.aspect ?? "portrait");
                          setSeed(String(job.seed));
                          setFast(job.fast ?? true);
                          setSelfCorrection(job.self_correction ?? false);
                          setTarget(job.inputs[0] && !job.inputs[0].deleted ? job.inputs[0] : null);
                          setReference(null);
                          setDomain("image");
                          setView("studio");
                          setLinkedJob(null);
                          window.scrollTo({ top: 0, behavior: "smooth" });
                        }}
                      >
                        复用人脸参考参数
                      </button>
                    )}
                    {job.workflow === "long_video" && (
                      <button
                        type="button"
                        className="quiet"
                        disabled={busy || Boolean(pendingSubmission)}
                        onClick={() => {
                          setWorkflow("long_video");
                          setDomain("video");
                          setView("studio");
                          setTarget(
                            job.inputs.find((file) => file.id === job.target_id && !file.deleted) ??
                              null,
                          );
                          setLinkedJob({ ...job });
                          window.scrollTo({ top: 0, behavior: "smooth" });
                        }}
                      >
                        复用长视频参数
                      </button>
                    )}
                    {job.workflow === "i2v" && (
                      <>
                        <p className="hint">
                          采样 {job.video_sample_frames ?? "—"} 帧 · 后端执行{" "}
                          {job.video_execution_seconds != null
                            ? `${job.video_execution_seconds.toFixed(1)} 秒（含模型加载，不含排队）`
                            : "待记录"}
                        </p>
                        {job.video_sampling_cached && (
                          <p className="hint">本次采样命中缓存，不能用于测速。</p>
                        )}
                        <button
                          type="button"
                          className="quiet"
                          disabled={busy || Boolean(pendingSubmission)}
                          onClick={() => {
                            setWorkflow("i2v");
                            setDomain("video");
                            setView("studio");
                            setVideoModel(job.video_model ?? "h3");
                            setVideoSteps(
                              isFlashModel(job.video_model ?? "h3") ? (job.video_steps ?? 6) : 6,
                            );
                            setSeconds(job.seconds ?? 5);
                            setPrompt(job.prompt);
                            setSeed(String(job.seed));
                            setTarget(
                              job.inputs[0] && !job.inputs[0].deleted ? job.inputs[0] : null,
                            );
                            setLinkedJob(null);
                            window.scrollTo({ top: 0, behavior: "smooth" });
                          }}
                        >
                          复用视频参数
                        </button>
                      </>
                    )}
                    {job.error && <p className="error-text">{job.error}</p>}
                    <div className="job-meta">
                      <button
                        type="button"
                        className="danger quiet"
                        disabled={busy}
                        onClick={() => void removeJobs([job.id])}
                      >
                        删除作业
                      </button>
                      <span>
                        {new Date(job.created_at).toLocaleString("zh-CN")} · Seed{" "}
                        {job.seed ?? "随机"}
                      </span>
                      {!activeStatuses.has(job.status) && job.status !== "deleted" && (
                        <button
                          type="button"
                          className="danger quiet"
                          disabled={busy}
                          onClick={() => setConfirmJob(job)}
                        >
                          删除电脑副本
                        </button>
                      )}
                    </div>
                  </article>
                ))
              )}
            </section>
            {!linkedJob && (
              <nav className="pagination" aria-label="历史分页">
                <button
                  type="button"
                  disabled={history.page <= 1 || history.loading}
                  onClick={() => history.setPage(history.page - 1)}
                >
                  上一页
                </button>
                <span>
                  第 {history.page} / {Math.max(1, Math.ceil(history.total / 12))} 页 · 共{" "}
                  {history.total} 条
                </span>
                <button
                  type="button"
                  disabled={history.page >= Math.ceil(history.total / 12) || history.loading}
                  onClick={() => history.setPage(history.page + 1)}
                >
                  下一页
                </button>
              </nav>
            )}
          </div>
          <footer>
            <details className="password-settings">
              <summary>修改访问口令</summary>
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  if (!validNewPassword) return;
                  void action(async () => {
                    const updated = await request<Session>("/password", csrf, {
                      method: "POST",
                      body: JSON.stringify({ password: newPassword }),
                    });
                    setSession(updated);
                    setNewPassword("");
                    setConfirmPassword("");
                    setNotice("已更新，此设备记住30天");
                  });
                }}
              >
                <p className="hint">
                  设置 6 至 128 个字符，支持中文。请直接在这里输入，不需要把口令发到聊天里。
                </p>
                <label htmlFor="new-password">新访问口令</label>
                <input
                  id="new-password"
                  type="password"
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(event) => setNewPassword(event.target.value)}
                />
                <label htmlFor="confirm-password">再次输入新口令</label>
                <input
                  id="confirm-password"
                  type="password"
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(event) => setConfirmPassword(event.target.value)}
                />
                {newPassword && (passwordLength < 6 || passwordLength > 128) && (
                  <p className="error-text">口令需要 6 至 128 个字符。</p>
                )}
                {confirmPassword && newPassword !== confirmPassword && (
                  <p className="error-text">两次输入的口令不一致。</p>
                )}
                <button type="submit" className="primary" disabled={busy || !validNewPassword}>
                  保存新口令
                </button>
              </form>
            </details>
            <p>图片、视频和语音在你的电脑上处理。下载后请确认手机已保存，再删除电脑副本。</p>
            <button
              type="button"
              className="quiet"
              disabled={busy}
              onClick={() =>
                void action(async () => {
                  await request("/logout", csrf, { method: "POST" });
                  setSession({ authenticated: false, csrf_token: null });
                  setLinkedJob(null);
                  setPicker(null);
                  setView("studio");
                  setTarget(null);
                  setReference(null);
                  setVideoTarget(null);
                  setPassword("");
                })
              }
            >
              退出登录
            </button>
          </footer>
        </main>
      )}
      {session?.authenticated &&
        view === "studio" &&
        domain === "video" &&
        isVideoTargetWorkflow &&
        videoClip && (
          <VideoClipMaker
            key={videoClip.source?.id ?? "local"}
            csrf={csrf}
            source={videoClip.source}
            onClose={() => setVideoClip(null)}
            onSelect={(clip) => {
              setVideoTarget(clip);
              setVideoClip(null);
              filesChanged();
              setNotice(
                workflow === "video_motion_transfer"
                  ? "已使用截取的视频，可继续动作迁移。"
                  : "已使用截取的视频，可继续视频换头。",
              );
            }}
          />
        )}
      {session?.authenticated && picker && (
        <Assets
          csrf={csrf}
          selectionType={picker === "target" && isVideoTargetWorkflow ? "video" : "image"}
          revision={assetRevision}
          onChanged={assetsChanged}
          onClose={() => setPicker(null)}
          onSelect={(image) => {
            if (picker === "target" && isVideoTargetWorkflow) setVideoTarget(image);
            else if (picker === "target") setTarget(image);
            else {
              setReference(image);
              setHeadSwapDescription("");
            }
            setPicker(null);
          }}
        />
      )}
      {confirmJob && session?.authenticated && (
        <div className="modal-backdrop">
          <section
            className="modal panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-title"
          >
            <span className="eyebrow">清理电脑存储</span>
            <h2 id="delete-title">删除这些作品副本？</h2>
            <p>
              将删除此任务登记的上传图、生成图片、视频和临时文件。正在使用或被其他任务引用的图片会保留并说明原因。
            </p>
            <p className="hint">
              手机已下载的作品不受影响。浏览器发起下载不代表作品已存入相册，请先确认保存。
            </p>
            <div className="modal-actions">
              <button type="button" disabled={busy} onClick={() => setConfirmJob(null)}>
                暂时保留
              </button>
              <button
                type="button"
                className="delete-button"
                disabled={busy}
                onClick={() =>
                  void action(async () => {
                    const result = await request<{
                      deleted: boolean;
                      results: { id: string; deleted: boolean; error: string | null }[];
                    }>(`/jobs/${confirmJob.id}/files`, csrf, { method: "DELETE" });
                    const files = [...confirmJob.inputs, ...confirmJob.outputs];
                    setDeletionResults(
                      result.results.map((item) => ({
                        ...item,
                        name: files.find((file) => file.id === item.id)?.name || item.id,
                      })),
                    );
                    setNotice(
                      result.deleted
                        ? "电脑副本已删除。"
                        : `部分副本未删除：${result.results
                            .filter((r) => !r.deleted)
                            .map((r) => r.error || r.id)
                            .join("；")}`,
                    );
                    setConfirmJob(null);
                    const deletedIds = new Set(
                      result.results.filter((item) => item.deleted).map((item) => item.id),
                    );
                    markFilesDeleted([...deletedIds]);
                    const updated = await request<Job>(`/jobs/${confirmJob.id}`);
                    history.updateJob(updated);
                    if (linkedJob?.id === updated.id) setLinkedJob(updated);
                    history.refresh();
                    filesChanged();
                  })
                }
              >
                {busy ? "正在删除…" : "确认删除"}
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
