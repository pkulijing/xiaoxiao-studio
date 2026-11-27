---
name: hf-download
description: 为本项目下载模型权重时优先查找 ModelScope；必须使用 Hugging Face 时，通过 hfd、aria2c 和 hf-mirror.net 直连下载指定文件并支持续传。
---

# HF 模型下载

> 读者：为本项目准备模型权重的 Coding Agent · 直连下载指定 HF 文件，避免消耗代理流量

优先查找 ModelScope。必须使用 HF 时，采用 `hfd + aria2c + https://hf-mirror.net`，按需下载到项目 `models/`，并让程序加载本地文件；不要整仓下载大型模型。此流程用于显式下载，不是 SDK 的透明换源方案。

## 准备

1. 检查 `bash`、`curl`、`jq`、`aria2c`；缺依赖时报告具体缺项，不擅自安装。
2. 从 `https://hf-mirror.com/hfd/hfd.sh` 下载 hfd 到本次操作的临时目录，使用 `curl --noproxy '*' --fail --location` 并指定输出文件。确认下载成功、检查脚本后再执行，不通过管道执行远程代码，不安装到 `~/.local/bin`、新增服务或修改全局配置。
3. 确认脚本支持 `--include`、`--local-dir`、`--revision`、`-x`、`-j` 和 `HF_ENDPOINT`。仅修改临时副本，禁止下载器读取个人配置并启用代理：
   - 将 `aria2c --quiet=true` 改为 `aria2c --no-conf --all-proxy="" --quiet=true`。
   - 若使用 wget，将 `wget -x -nH` 改为 `wget --no-config --no-proxy -x -nH`。
   - 找不到预期位置时，先检查新版实现，不盲目替换。修改后运行 `bash -n`。

## 下载

按用户需求确定仓库、文件和目标目录。将临时脚本的绝对路径赋给 `hfd_script`，项目根绝对路径赋给 `project_root`。以下示例仅下载 H3 的 VAE；实际使用时替换仓库、文件和目录：

```sh
env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
    -u http_proxy -u https_proxy -u all_proxy \
    -u HF_TOKEN -u HUGGING_FACE_HUB_TOKEN -u HUGGINGFACE_HUB_TOKEN \
    NO_PROXY='*' no_proxy='*' \
    HF_ENDPOINT=https://hf-mirror.net \
    HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 \
    bash "$hfd_script" Comfy-Org/MiniMax-H3 \
    --include 'vae/minimax_h3_video_vae_fp16.safetensors' \
    --local-dir "$project_root/models/MiniMax-H3" -x 4 -j 1
```

其他选项使用 hfd 原生参数；固定版本时加 `--revision`。不继承用户 Token；遇到私有或 gated 仓库时停止并说明认证需求，不擅自向镜像发送凭据。

## 失败与验收

- 失败时保留目标目录中的 `.hfd`、`.aria2` 状态文件，以相同参数和目标目录重试续传。检查 `.hfd/download.log`，报告命令、工具版本和具体错误；不自动切换官方地址、开启代理或修改 Clash 规则。
- 完成后确认所选文件全部下载成功、大小符合仓库元数据；来源提供校验和时核对。仅存在文件或部分分块成功不能视为完整权重下载成功。
- 交付本地路径，并将后续推理配置指向该路径。

## 已知验证范围

原始记录（2026-11-27）：本机已通过此路线完整下载小型模型权重，并验证大权重的部分字节读取，尚未验证所有大模型完整下载。原生 `hf 1.14.0` 经 `.net` 下载 GPT-2 `config.json` 成功，但 `model.safetensors --dry-run` 因缺少 commit hash 失败；仅设置 `HF_ENDPOINT` 不能据此视为已验证的大权重下载方案。
