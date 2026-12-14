import release from "./videoMp3Release.json";
import "./MobileTools.css";

export function MobileTools() {
  return (
    <div className="shell mobile-tools">
      <header>
        <a className="brand" href="/">
          ✳ 小小画室
        </a>
        <a href="/">返回画室 ↗</a>
      </header>
      <main>
        <section className="panel tool-hero">
          <span className="eyebrow">OFFLINE · ANDROID · MP3</span>
          <h1>把视频，变成随身听。</h1>
          <p>声音提取 · 视频提取、WAV 转 MP3、MP3 / WAV 合并，一个离线小工具。</p>
          <p className="muted">在手机本地处理，无需登录、无需联网，视频和音频不用上传。</p>
          <a className="tool-download" href="/tools/video-mp3/video-mp3.apk" download>
            下载 Android APK · {Math.ceil(release.bytes / 1024)} KB ↓
          </a>
          <p className="muted">
            v{release.version} 试用版 · Android 8.0 及以上 · 支持 vivo 等安卓手机
          </p>
        </section>
        <section className="panel">
          <h2>选一个视频，留下它的声音。</h2>
          <ol className="tool-steps">
            <li>
              <strong>安装并选择视频</strong>
              <p>
                下载 APK
                后打开安装。启动「声音提取」，点击「选择视频」；也可在相册中分享视频到本工具。
              </p>
            </li>
            <li>
              <strong>转换并试听</strong>
              <p>
                点击「转换为
                MP3」，保持页面打开，完成后可试听。只去掉画面，背景音乐和其他声音也会保留。
              </p>
            </li>
            <li>
              <strong>保存到手机</strong>
              <p>
                点击「保存 MP3 到手机」，选择下载目录或其他位置。保存后可以分享给其他
                App，原视频会保留。
              </p>
            </li>
          </ol>
        </section>
        <section className="panel">
          <h2>WAV 转 MP3，也能把几段声音接起来。</h2>
          <p>在「WAV 转 MP3」中选择 WAV 文件，转换、试听后保存或分享。</p>
          <p>
            在「音频合并」中添加多段 MP3 /
            WAV，可以混合选择、调整顺序和移除；按顺序拼接，不叠加、不加间隔。输出可选 MP3 或 WAV。
          </p>
          <p>这些功能只做普通音频编解码，不调用模型。合并会统一采样率和声道，原文件保留。</p>
        </section>
        <section className="panel">
          <h2>简单，也有边界。</h2>
          <p>
            默认输出 128 kbps
            MP3，保留单声道或立体声。使用视频的第一条音轨，不做降噪、人声分离或文字转写。
          </p>
          <p>
            支持的输入格式取决于手机的系统解码器。没有音轨、损坏文件或暂不支持的音轨会显示失败原因。转换中可以取消；应用退出或被系统关闭时需重新转换。
          </p>
          <p>安装时若系统询问是否允许当前浏览器安装应用，请按提示允许本次安装。</p>
          <a href="/tools/video-mp3/video-mp3-source.zip" download>
            完整源码与许可
          </a>
          <details>
            <summary>文件校验 SHA-256</summary>
            <code className="tool-checksum">{release.sha256}</code>
          </details>
        </section>
      </main>
    </div>
  );
}
