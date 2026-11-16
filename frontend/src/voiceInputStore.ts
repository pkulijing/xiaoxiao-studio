import { createJobId } from "./id";
export type InputFrame = { sequence: number; flags: number; pcm: ArrayBuffer };
export type StoredInput = {
  stream: string;
  next: number;
  acknowledged: number;
  samples: number;
  frames: InputFrame[];
};
export interface VoiceInputStore {
  open(job: string, stream: string): Promise<StoredInput>;
  put(job: string, frame: InputFrame): Promise<void>;
  acknowledge(job: string, sequence: number, samples: number): Promise<void>;
}

/** 未收到服务端持久保存确认的录音，跨页面重载保留。 */
export class IndexedVoiceInputStore implements VoiceInputStore {
  private readonly owner = createJobId();
  private database: Promise<IDBDatabase> | null = null;
  private db() {
    this.database ??= new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("minimax-voice-input-v2", 1);
      request.onupgradeneeded = () => {
        request.result.createObjectStore("sessions", { keyPath: "job" });
        request.result.createObjectStore("frames", { keyPath: ["job", "sequence"] });
      };
      request.onsuccess = () => {
        request.result.onversionchange = () => request.result.close();
        resolve(request.result);
      };
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error("录音暂存库被其他页面阻塞"));
    });
    return this.database;
  }
  private done(tx: IDBTransaction) {
    return new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onabort = tx.onerror = () => reject(tx.error ?? new Error("录音保存失败"));
    });
  }
  async open(job: string, stream: string): Promise<StoredInput> {
    const db = await this.db();
    const tx = db.transaction(["sessions", "frames"], "readwrite");
    const complete = this.done(tx);
    const meta = tx.objectStore("sessions").get(job);
    const chunks = tx.objectStore("frames").getAll(IDBKeyRange.bound([job, 0], [job, 0xffffffff]));
    meta.onsuccess = () => {
      const value = meta.result ?? { job, stream, next: 0, acknowledged: -1, samples: 0 };
      tx.objectStore("sessions").put({ ...value, owner: this.owner });
    };
    await complete;
    const result: StoredInput = {
      ...(meta.result ?? { stream, next: 0, acknowledged: -1, samples: 0 }),
      frames: chunks.result.map(({ sequence, flags, pcm }) => ({ sequence, flags, pcm })),
    };
    return result;
  }
  async put(job: string, frame: InputFrame) {
    const db = await this.db();
    const tx = db.transaction(["sessions", "frames"], "readwrite");
    const complete = this.done(tx);
    const meta = tx.objectStore("sessions").get(job);
    meta.onsuccess = () => {
      if (meta.result?.owner !== this.owner) {
        tx.abort();
        return;
      }
      tx.objectStore("sessions").put({
        ...meta.result,
        next: Math.max(meta.result.next, frame.sequence + 1),
      });
      tx.objectStore("frames").put({ job, ...frame });
    };
    await complete;
  }
  async acknowledge(job: string, sequence: number, samples: number) {
    const db = await this.db();
    const tx = db.transaction(["sessions", "frames"], "readwrite");
    const complete = this.done(tx);
    const meta = tx.objectStore("sessions").get(job);
    meta.onsuccess = () => {
      if (meta.result?.owner !== this.owner) {
        tx.abort();
        return;
      }
      tx.objectStore("sessions").put({ ...meta.result, acknowledged: sequence, samples });
    };
    tx.objectStore("frames").delete(IDBKeyRange.bound([job, 0], [job, sequence]));
    await complete;
  }
}
