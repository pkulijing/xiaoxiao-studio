/** 按连续采样位置重采样，避免每个浏览器回调独立取整造成时钟漂移。 */
export class Pcm16Encoder {
  private pending: number[] = [];
  private position = 0;
  private frame: number[] = [];
  constructor(private readonly sampleRate: number) {
    if (!Number.isFinite(sampleRate) || sampleRate < 16000) throw new Error("采样率无效");
  }
  feed(input: Float32Array): ArrayBuffer[] {
    this.pending.push(...input);
    const result: ArrayBuffer[] = [];
    const ratio = this.sampleRate / 16000;
    while (this.position + 1 < this.pending.length) {
      const index = Math.floor(this.position);
      const fraction = this.position - index;
      const value = this.pending[index] * (1 - fraction) + this.pending[index + 1] * fraction;
      this.frame.push(Math.round(Math.max(-1, Math.min(1, value)) * (value < 0 ? 32768 : 32767)));
      this.position += ratio;
      if (this.frame.length === 1280) {
        const packet = new ArrayBuffer(2560);
        const view = new DataView(packet);
        for (let i = 0; i < this.frame.length; i++) view.setInt16(i * 2, this.frame[i], true);
        result.push(packet);
        this.frame = [];
      }
    }
    const consumed = Math.min(Math.floor(this.position), this.pending.length);
    this.pending = this.pending.slice(consumed);
    this.position -= consumed;
    return result;
  }
  flush(): ArrayBuffer | null {
    while (this.position < this.pending.length) {
      const i = Math.floor(this.position);
      const next = Math.min(i + 1, this.pending.length - 1);
      const value =
        this.pending[i] * (1 - (this.position - i)) + this.pending[next] * (this.position - i);
      this.frame.push(Math.round(Math.max(-1, Math.min(1, value)) * (value < 0 ? 32768 : 32767)));
      this.position += this.sampleRate / 16000;
    }
    this.pending = [];
    this.position = 0;
    if (!this.frame.length) return null;
    const packet = new ArrayBuffer(this.frame.length * 2);
    const view = new DataView(packet);
    this.frame.forEach((sample, i) => {
      view.setInt16(i * 2, sample, true);
    });
    this.frame = [];
    return packet;
  }
}

type CaptureDependencies = {
  getUserMedia: (constraints: MediaStreamConstraints) => Promise<MediaStream>;
  context: () => AudioContext;
};
export class VoiceCapture {
  private closed = false;
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private processor: ScriptProcessorNode | null = null;
  private encoder: Pcm16Encoder | null = null;
  private muted = false;
  private encodingRate = 16000;
  constructor(
    private readonly onPacket: (packet: ArrayBuffer) => void,
    private readonly dependencies: CaptureDependencies = {
      getUserMedia: (constraints) => navigator.mediaDevices.getUserMedia(constraints),
      context: () => new AudioContext({ sampleRate: 16000 }),
    },
  ) {}
  async start() {
    const stream = await this.dependencies.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    if (this.closed) {
      for (const track of stream.getTracks()) track.stop();
      return;
    }
    this.stream = stream;
    for (const track of stream.getTracks()) track.enabled = !this.muted;
    try {
      this.context = this.dependencies.context();
      await this.context.resume();
      if (this.closed) return;
      this.encodingRate = this.context.sampleRate;
      this.encoder = new Pcm16Encoder(this.encodingRate);
      this.source = this.context.createMediaStreamSource(stream);
      // 采样节点输出始终为静音；连接 destination 仅保持浏览器处理回调运转。
      this.processor = this.context.createScriptProcessor(1024, 1, 1);
      this.processor.onaudioprocess = (event) => {
        event.outputBuffer.getChannelData(0).fill(0);
        if (this.closed || this.muted) return;
        // 使用实际输入块的采样率，设备切换时先保存旧编码器尾块。
        if (event.inputBuffer.sampleRate !== this.encodingRate) {
          this.flush();
          if (this.closed || this.muted) return;
          this.encodingRate = event.inputBuffer.sampleRate;
          this.encoder = new Pcm16Encoder(this.encodingRate);
        }
        for (const packet of this.encoder?.feed(event.inputBuffer.getChannelData(0)) ?? []) {
          this.onPacket(packet);
        }
      };
      this.source.connect(this.processor);
      this.processor.connect(this.context.destination);
    } catch (error) {
      this.close();
      throw error;
    }
  }
  flush() {
    const tail = this.encoder?.flush();
    if (tail) this.onPacket(tail);
  }
  mute(value: boolean) {
    if (this.muted === value) return;
    this.muted = value;
    if (value) this.flush();
    // 不把静音前残留半块拼进恢复后的新话语。
    if (this.context) this.encoder = new Pcm16Encoder(this.encodingRate);
    for (const track of this.stream?.getAudioTracks() ?? []) track.enabled = !value;
  }
  close() {
    if (this.closed) return;
    this.closed = true;
    if (this.processor) this.processor.onaudioprocess = null;
    this.source?.disconnect();
    this.processor?.disconnect();
    for (const track of this.stream?.getTracks() ?? []) track.stop();
    if (this.context) void this.context.close().catch(() => {});
    this.encoder = null;
  }
}
