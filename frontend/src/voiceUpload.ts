/** 仅排队最近400ms采音，按PCM时钟发送；拥塞时丢旧帧，不追赶历史积压。 */
export class VoiceUpload {
  private queue: { packet: ArrayBuffer; at: number }[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  private previous = performance.now();
  private credit = 5120;
  private gap = false;
  private closed = false;
  constructor(
    private readonly socket: () => Pick<WebSocket, "readyState" | "bufferedAmount" | "send"> | null,
    private readonly onGap: () => void,
    private readonly onError: (error: unknown) => void,
  ) {}
  push(packet: ArrayBuffer) {
    if (this.closed) return;
    this.queue.push({ packet, at: performance.now() });
    if (this.queue.length > 5) {
      this.queue.shift();
      this.markGap();
    }
    this.flush();
  }
  private markGap() {
    if (!this.gap) this.onGap();
    this.gap = true;
  }
  private flush() {
    if (this.closed) return;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const now = performance.now();
    this.credit = Math.min(5120, this.credit + Math.max(0, now - this.previous) * 32);
    this.previous = now;
    while (this.queue.length && now - this.queue[0].at > 400) {
      this.queue.shift();
      this.markGap();
    }
    const socket = this.socket();
    try {
      while (
        socket?.readyState === 1 &&
        this.queue.length &&
        socket.bufferedAmount <= 7680 &&
        this.credit >= this.queue[0].packet.byteLength
      ) {
        if (this.gap) {
          socket.send(JSON.stringify({ type: "audio_gap" }));
          this.gap = false;
        }
        const next = this.queue.shift();
        if (!next) break;
        socket.send(next.packet);
        this.credit -= next.packet.byteLength;
      }
    } catch (error) {
      this.close();
      this.onError(error);
      return;
    }
    if (this.queue.length) this.timer = setTimeout(() => this.flush(), 20);
  }
  clear() {
    this.queue = [];
    this.gap = false;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
  close() {
    this.closed = true;
    this.clear();
  }
}
