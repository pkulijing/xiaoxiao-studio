import { useCallback, useEffect, useRef, useState } from "react";
import { pauseAudioPlayers } from "./AudioPlayer";

/** 短句、源录音和参考音共享麦克风授权、编码与回收。 */
export function useAudioRecording({
  maxSeconds,
  onRecorded,
  onError,
  filename = "现场录音",
}: {
  maxSeconds: number;
  onRecorded: (file: File, seconds: number) => void;
  onError: (message: string) => void;
  filename?: string;
}) {
  const [recording, setRecording] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const latest = useRef({ maxSeconds, onRecorded, onError, filename });
  latest.current = { maxSeconds, onRecorded, onError, filename };
  const alive = useRef(false);
  const version = useRef(0);
  const pending = useRef(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const capture = useRef<MediaStream | null>(null);
  const ticker = useRef<number | undefined>(undefined);
  const release = useCallback(() => {
    clearInterval(ticker.current);
    ticker.current = undefined;
    const current = recorder.current;
    recorder.current = null;
    if (current) {
      current.ondataavailable = null;
      current.onstop = null;
      current.onerror = null;
      if (current.state !== "inactive") current.stop();
    }
    for (const track of capture.current?.getTracks() ?? []) track.stop();
    capture.current = null;
  }, []);
  const cancel = useCallback(() => {
    version.current++;
    pending.current = false;
    release();
    if (alive.current) {
      setRecording(false);
      setRequesting(false);
    }
  }, [release]);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      cancel();
    };
  }, [cancel]);
  const unavailable = !globalThis.isSecureContext
    ? "现场录音需要 HTTPS 安全连接，请使用 HTTPS 网址，或在本机 localhost 打开。也可以上传已有录音。"
    : !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined"
      ? "当前浏览器不支持现场录音，请使用支持录音的浏览器，或上传已有录音。"
      : "";
  async function start() {
    if (unavailable || pending.current || recorder.current) return;
    const generation = ++version.current;
    pending.current = true;
    setRequesting(true);
    const { maxSeconds: limit, filename: name } = latest.current;
    try {
      pauseAudioPlayers();
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!alive.current || generation !== version.current) {
        for (const track of stream.getTracks()) track.stop();
        return;
      }
      capture.current = stream;
      const mime = [
        "audio/webm;codecs=opus",
        "audio/mp4",
        "audio/ogg;codecs=opus",
        "audio/webm",
      ].find(
        (type) =>
          typeof MediaRecorder.isTypeSupported === "function" &&
          MediaRecorder.isTypeSupported(type),
      );
      const current = mime
        ? new MediaRecorder(stream, { mimeType: mime })
        : new MediaRecorder(stream);
      recorder.current = current;
      const chunks: Blob[] = [];
      const started = performance.now();
      current.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      current.onstop = () => {
        if (!alive.current || generation !== version.current) return;
        const seconds = Math.min(limit, Math.round((performance.now() - started) / 100) / 10);
        const type = current.mimeType || mime || "audio/webm";
        const extension = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
        const file = new File(chunks, `${name}.${extension}`, { type });
        release();
        setRecording(false);
        if (file.size) latest.current.onRecorded(file, seconds);
        else latest.current.onError("没有录到声音，请检查麦克风后重试。");
      };
      current.onerror = () => {
        cancel();
        latest.current.onError("录音失败，请检查麦克风权限后重试。");
      };
      current.start();
      setElapsed(0);
      setRecording(true);
      ticker.current = window.setInterval(() => {
        const seconds = (performance.now() - started) / 1000;
        setElapsed(Math.min(limit, seconds));
        if (seconds >= limit && current.state !== "inactive") current.stop();
      }, 100);
    } catch (reason) {
      if (alive.current && generation === version.current) {
        release();
        latest.current.onError(
          reason instanceof Error
            ? `无法开始录音：${reason.message}`
            : "无法开始录音，请检查麦克风权限。",
        );
      }
    } finally {
      if (alive.current && generation === version.current) {
        pending.current = false;
        setRequesting(false);
      }
    }
  }
  function stop() {
    if (recorder.current?.state !== "inactive") recorder.current?.stop();
  }
  return { recording, requesting, elapsed, unavailable, start, stop, cancel };
}
