import { IndexedVoiceInputStore, type InputFrame, type VoiceInputStore } from "./voiceInputStore";

export type UploadState = {
  pendingSeconds: number;
  paused: boolean;
  connected: boolean;
  storageError: boolean;
  confirmedSamples: number;
};
type Options = { job: string; stream: string; store?: VoiceInputStore };
/** 未确认录音最多60秒；持久保存、按序发送和重传，确认后才删除。 */
export class VoiceUpload {
  static readonly MAX_BYTES = 1920000;
  private static handoffs = new Map<string, VoiceUpload>();
  private frames: (InputFrame & { saved: boolean })[] = [];
  private next = 0;
  private acknowledged = -1;
  private sent = -1;
  private confirmedSamples = 0;
  private connected = false;
  private paused = false;
  private storageError = false;
  private closed = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private operations: Promise<void> = Promise.resolve();
  private readonly store: VoiceInputStore;
  stream: string;
  readonly ready: Promise<void>;
  constructor(
    private readonly socket: () => Pick<WebSocket, "readyState" | "bufferedAmount" | "send"> | null,
    private readonly onState: (state: UploadState) => void,
    private readonly onError: (error: unknown) => void,
    private readonly options: Options,
  ) {
    this.stream = options.stream;
    this.store = options.store ?? new IndexedVoiceInputStore();
    this.ready = this.restore();
  }
  private async restore() {
    const prior = VoiceUpload.handoffs.get(this.options.job);
    if (prior) {
      await prior.ready.catch(() => {});
      await prior.settled();
    }
    const stored = await this.store.open(this.options.job, this.options.stream);
    this.stream = stored.stream;
    this.next = stored.next;
    this.acknowledged = this.sent = stored.acknowledged;
    this.confirmedSamples = stored.samples;
    const restored = new Map(stored.frames.map((f) => [f.sequence, { ...f, saved: true }]));
    if (prior && prior.stream === stored.stream) {
      for (const frame of prior.frames) {
        if (frame.sequence > stored.acknowledged && !restored.has(frame.sequence))
          restored.set(frame.sequence, { ...frame, saved: false });
      }
      this.next = Math.max(this.next, prior.next);
    }
    this.frames = [...restored.values()].sort((a, b) => a.sequence - b.sequence);
    if (this.pendingBytes > VoiceUpload.MAX_BYTES || this.frames.length > 1500)
      throw new Error("录音暂存数据超过安全上限");
    for (const frame of this.frames.filter((f) => !f.saved)) {
      try {
        await this.store.put(this.options.job, frame);
        frame.saved = true;
      } catch (error) {
        this.saveFailure(error);
        break;
      }
    }
    if (VoiceUpload.handoffs.get(this.options.job) === prior)
      VoiceUpload.handoffs.delete(this.options.job);
    this.paused = this.storageError || this.pendingBytes >= VoiceUpload.MAX_BYTES - 5120;
    this.publish();
  }

  private get pendingBytes() {
    return this.frames.reduce((n, f) => n + f.pcm.byteLength, 0);
  }
  get state(): UploadState {
    return {
      pendingSeconds: this.pendingBytes / 32000,
      paused: this.paused,
      connected: this.connected,
      storageError: this.storageError,
      confirmedSamples: this.confirmedSamples,
    };
  }
  private publish() {
    if (!this.closed) this.onState(this.state);
  }
  private saveFailure(error: unknown) {
    const first = !this.storageError;
    this.storageError = true;
    this.paused = true;
    this.publish();
    if (first) this.onError(error);
  }
  push(pcm: ArrayBuffer, flags = 0) {
    if (this.closed) return;
    if (this.pendingBytes + pcm.byteLength > VoiceUpload.MAX_BYTES || this.frames.length >= 1500) {
      this.paused = true;
      this.publish();
      this.onError(new Error("录音缓存已满，录音已暂停"));
      return;
    }
    const frame = { sequence: this.next++, flags, pcm, saved: false };
    this.frames.push(frame);
    if (this.pendingBytes >= VoiceUpload.MAX_BYTES - 5120) this.paused = true;
    this.operations = this.operations.then(async () => {
      try {
        await this.store.put(this.options.job, frame);
        frame.saved = true;
        this.flush();
      } catch (error) {
        this.saveFailure(error);
      }
    });
    // 先固定本块的持久化顺序，再通知UI；暂停回调可能同步加入边界。
    this.publish();
  }
  boundary() {
    this.push(new ArrayBuffer(0), 1);
  }
  settled() {
    return this.operations;
  }
  connect(sequence: number, samples: number) {
    if (sequence < this.acknowledged || sequence >= this.next || !Number.isInteger(sequence)) {
      throw new Error("服务端录音确认与本地记录不一致，录音已保留");
    }
    this.connected = true;
    this.sent = sequence;
    if (sequence > this.acknowledged) void this.acknowledge(sequence, samples).catch(this.onError);
    else {
      this.publish();
      this.flush();
    }
  }
  disconnect() {
    this.connected = false;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.publish();
  }
  async acknowledge(sequence: number, samples: number) {
    if (!Number.isInteger(sequence) || sequence < this.acknowledged || sequence >= this.next)
      throw new Error("录音确认序号越界");
    const expected =
      this.confirmedSamples +
      this.frames
        .filter((f) => f.sequence <= sequence)
        .reduce((n, f) => n + f.pcm.byteLength / 2, 0);
    if (samples !== expected) throw new Error("录音确认样本数不一致");
    const operation = this.operations.then(async () => {
      await this.store.acknowledge(this.options.job, sequence, samples);
      this.frames = this.frames.filter((f) => f.sequence > sequence);
      this.acknowledged = sequence;
      this.confirmedSamples = samples;
      this.publish();
      this.flush();
    });
    this.operations = operation.catch((error) => this.saveFailure(error));
    return operation;
  }
  resumeCapture() {
    if (this.pendingBytes < VoiceUpload.MAX_BYTES - 5120 && !this.storageError) {
      this.paused = false;
      this.publish();
    }
  }
  async retryStorage() {
    await this.operations;
    for (const f of this.frames.filter((f) => !f.saved)) {
      await this.store.put(this.options.job, f);
      f.saved = true;
    }
    this.storageError = false;
    this.resumeCapture();
    this.flush();
  }
  private flush() {
    if (this.closed || !this.connected) return;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const socket = this.socket();
    let flight = this.frames
      .filter((f) => f.sequence <= this.sent)
      .reduce((n, f) => n + f.pcm.byteLength, 0);
    try {
      for (const frame of this.frames) {
        if (frame.sequence <= this.sent) continue;
        if (
          !frame.saved ||
          socket?.readyState !== 1 ||
          flight + frame.pcm.byteLength > 32000 ||
          socket.bufferedAmount > 32000
        )
          break;
        const packet = new ArrayBuffer(12 + frame.pcm.byteLength);
        const view = new DataView(packet);
        view.setUint32(0, 0x56433032);
        view.setUint32(4, frame.sequence);
        view.setUint32(8, frame.flags);
        new Uint8Array(packet, 12).set(new Uint8Array(frame.pcm));
        socket.send(packet);
        this.sent = frame.sequence;
        flight += frame.pcm.byteLength;
      }
    } catch {
      this.disconnect();
      return;
    }
    if (
      socket?.readyState === 1 &&
      this.frames.some((f) => f.saved && f.sequence > this.sent) &&
      flight < 32000
    )
      this.timer = setTimeout(() => this.flush(), 20);
  }
  close() {
    VoiceUpload.handoffs.set(this.options.job, this);
    this.closed = true;
    this.disconnect();
  }
}
