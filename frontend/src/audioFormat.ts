export type AudioFormat = "mp3" | "wav";
export function readAudioFormat(): AudioFormat {
  try {
    return localStorage.getItem("studio-audio-format") === "wav" ? "wav" : "mp3";
  } catch {
    return "mp3";
  }
}
export function saveAudioFormat(format: AudioFormat) {
  try {
    localStorage.setItem("studio-audio-format", format);
  } catch {
    /* 当前页面仍保留用户选择。 */
  }
}
