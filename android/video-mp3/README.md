# 声音提取 Android

> 读者：维护或重新构建 APK 的开发者 · 如何构建、验证与替换 MP3 编码实现

Android 8.0+ 原生离线工具（1.1.0）。支持视频转 MP3、WAV 转 MP3，以及 MP3 / WAV 混合多选后按顺序合并。合并列表支持上移、下移和移除，输出可选 MP3 或 WAV；不加间隔、不叠加。MediaExtractor / MediaCodec 解码第一条音轨（WAV 通过独立 RIFF 解析器流式读取 PCM8/16/24/32 或 float32，不依赖系统 WAV 解码器），jump3r 编码为 128 kbps MP3。流式统一为 44.1 kHz 立体声 PCM16，使用线性插值重采样，单声道复制为双声道；MP3 会重新有损编码。无网络、存储或麦克风权限；系统文件选择器按选择授权读取文件。支持单声道和立体声；其他声道数、缺失音轨、解码错误会明确报错。原文件不会修改。

保持应用页面打开完成转换，之后试听并使用系统文件选择器保存。转换结果暂存在应用缓存，保存后才能在其他应用分享。支持 `ACTION_SEND video/*` 与 MP3/WAV 的 `ACTION_SEND` / `ACTION_SEND_MULTIPLE`。系统终止进程会中断正在进行的转换，重新打开后可重新选择视频；APK 不承诺后台或锁屏转换。

## 构建与验收

在本目录运行 `./build.sh`；需要 JDK 17+、Android SDK platform android-36 / build-tools 36.0.0、zip/unzip。可用 `ANDROID_SDK_ROOT`、`ANDROID_PLATFORM`、`ANDROID_BUILD_TOOLS` 覆盖 SDK 路径与版本。签名参数通过环境变量 `MP3_SIGNING_KEYSTORE` / `MP3_SIGNING_PASSWORD` 提供，真实值仅放本地项目根 `.env.local`，不要提交私钥。重新安装更新必须沿用同一签名；更换编码库重新构建可用自己的签名安装。

产物在 `build/video-mp3.apk`，完整可重建源码在 `build/video-mp3-source.zip`。脚本验证 jump3r 源包 SHA-256、编译 Java / DEX、运行编码边界测试、对齐并签名、校验 APK 签名。`tests/AudioPipelineTest.java` 覆盖分块连续性、采样率、声道、空音频和不完整帧，并生成不同采样率拼接的 WAV / MP3；`tests/EncoderTest.java` 生成不同声道和采样率的 2 秒双音样本，可使用 ffprobe/ffmpeg 独立解码核验音量、时长和声道。

手机验收：WAV 转 MP3 → 试听保存分享；混合添加 MP3 / WAV（不同采样率、单/双声道）→ 调整顺序、移除 → 分别输出 MP3 和 WAV → 核对顺序与时长；再选择带声音的视频 → 转换 → 试听 → 保存到 Downloads → 分享；再测相册分享导入、取消、无音轨、损坏文件、中文长文件名、旋转、返回退出和重新打开。开发测试使用的文件只放开发目录，不上传到用户资源。连接手机前，桌面测试不能代替 Android MediaCodec 与系统文件选择器真机验证。

仓库发布时，在根目录运行 `node scripts/package_video_mp3.mjs`，同样需提供签名环境变量；另外需要 Node.js、ffprobe / ffmpeg。该入口先构建和独立解码校验样本，再同步 APK、完整源码与校验信息到网站。

## 许可与源码

本 Android 子项目以 LGPL-2.1-or-later 发布，允许修改和为自身使用重新构建、替换库及调试修改。jump3r 1.0.5 为 Java LAME 移植，原始源包来自 Maven Central：`de.sciss:jump3r:1.0.5:sources`，上游 https://git.iem.at/sciss/jump3r 。原始源包与许可随源码交付；仅编译 `mp3` / `mpg` 核心，无桌面音频 API。库源码未改。参见 `vendor/LGPL-2.1.txt` 和源文件版权头；GNU GPL v2 全文在 `vendor/GPL-2.0.txt`。
