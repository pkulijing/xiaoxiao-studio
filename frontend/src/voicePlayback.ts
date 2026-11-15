export type VoiceAudioPacket = {
  turn_id: string;
  sequence: number;
  sample_rate: number;
  pcm: string;
};

/** 各音频块使用同一 AudioContext 时钟排队，不反复切换 audio.src。 */
export class VoicePlayback {
  private context: AudioContext | null = null;
  private turn: string | null = null;
  private sequence = 0;
  private end = 0;
  private samples = 0;
  private sources = new Set<AudioBufferSourceNode>();
  private closed = false;
  underruns = 0;
  constructor(
    private readonly onPlayed: (turn: string, samples: number) => void,
    private readonly createContext = () => new AudioContext(),
    private readonly onIdle: () => void = () => {},
  ) {}
  get playing() {
    return this.sources.size > 0;
  }
  async unlock() {
    if (this.closed) return;
    this.context ??= this.createContext();
    await this.context.resume();
    if (!this.closed && this.context.state !== "running")
      throw new Error("请允许浏览器播放声音后重新开始通话");
  }
  begin(turn: string) {
    this.stop();
    this.turn = turn;
    this.sequence = 0;
    this.samples = 0;
  }
  push(packet: VoiceAudioPacket) {
    if (this.closed || packet.turn_id !== this.turn) return;
    const context = this.context;
    if (!context || context.state !== "running")
      throw new Error("浏览器声音已暂停，请重新开始通话");
    if (packet.sequence < this.sequence) return;
    if (packet.sequence !== this.sequence) throw new Error("声音片段序号不连续，请重新开始通话");
    if (packet.sample_rate !== 24000 || packet.pcm.length > 256000)
      throw new Error("声音片段格式无效");
    const bytes = atob(packet.pcm);
    if (!bytes.length || bytes.length % 2) throw new Error("声音片段样本无效");
    const values = new Float32Array(bytes.length / 2);
    for (let i = 0; i < values.length; i++) {
      let sample = bytes.charCodeAt(i * 2) | (bytes.charCodeAt(i * 2 + 1) << 8);
      if (sample >= 32768) sample -= 65536;
      values[i] = sample / 32768;
    }
    const buffer = context.createBuffer(1, values.length, packet.sample_rate);
    buffer.copyToChannel(values, 0);
    if (Math.max(this.end, context.currentTime) + buffer.duration - context.currentTime > 30)
      throw new Error("声音缓冲超过30秒，请重新开始通话");
    if (this.sequence && this.end < context.currentTime) this.underruns += 1;
    const start = Math.max(this.end, context.currentTime + (this.sequence ? 0 : 0.04));
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    this.sources.add(source);
    const turn = packet.turn_id;
    source.onended = () => {
      const natural = this.sources.delete(source);
      source.disconnect();
      if (!natural || this.turn !== turn || this.closed) return;
      this.samples += values.length;
      this.onPlayed(turn, this.samples);
      if (!this.sources.size) this.onIdle();
    };
    source.start(start);
    this.end = start + buffer.duration;
    this.sequence += 1;
  }
  stop() {
    this.turn = null;
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    this.sources.clear();
    this.end = 0;
  }
  close() {
    if (this.closed) return;
    this.stop();
    this.closed = true;
    if (this.context) void this.context.close().catch(() => {});
  }
}
