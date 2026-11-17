/** Transport double: existing page tests keep their HTTP fixtures and can emit wire progress. */
export class TestUploadXHR {
  static latest: TestUploadXHR;
  upload = {
    onprogress: null as ((event: ProgressEvent) => void) | null,
    onload: null as (() => void) | null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;
  timeout = 0;
  status = 0;
  responseText = "";
  private url = "";
  private method = "";
  private headers = new Headers();
  private controller = new AbortController();
  constructor() {
    TestUploadXHR.latest = this;
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader(name: string, value: string) {
    this.headers.set(name, value);
  }
  send(body: FormData) {
    void fetch(this.url, {
      method: this.method,
      body,
      headers: this.headers,
      signal: this.controller.signal,
      credentials: "same-origin",
    })
      .then(async (response) => {
        const text = await response.text();
        if (this.controller.signal.aborted) return;
        this.status = response.status;
        this.responseText = text;
        this.upload.onload?.();
        this.onload?.();
      })
      .catch(() => {
        if (!this.controller.signal.aborted) this.onerror?.();
      });
  }
  abort() {
    this.controller.abort();
    this.onabort?.();
  }
}
