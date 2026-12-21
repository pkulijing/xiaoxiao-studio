# 极空间 Z2Pro（NAS）+ HomePC GPU Agent 部署手册

本方案将网页控制面部署在极空间 Z2Pro（ARM64 / 4 GB 内存）的 Docker 容器中，通过极空间自带 HTTPS 远程转发访问；HomePC（RTX 4090，长期开机）仅运行 `minimax-gpu-agent` 算力服务并保持 ComfyUI 只监听 `127.0.0.1:8188`。

> **第一步范围**：覆盖图片生成/编辑/换头、图生视频、分段长视频、视频换头/动作迁移、TTS/换声、音乐、SoulX/H3 对口型、参考音转写、音频工具、视频选段、历史与素材管理。持续口播、数字人对话、实时语音通话在第二步接入；夸克网盘导入暂不内置到 NAS 镜像。

---

## 1. HomePC 启动 `minimax-gpu-agent`

1. 初始化随机访问令牌（写入主仓库 `.env.local`，权限 `0600`）：

   ```bash
   bash scripts/run_gpu_agent.sh --init
   ```

2. 在 `.env.local` 中补充监听参数（仅内网访问）：

   ```dotenv
   GPU_AGENT_HOST=0.0.0.0
   GPU_AGENT_PORT=8190
   GPU_AGENT_ID=homepc-4090
   GPU_AGENT_LABEL=HomePC RTX 4090
   GPU_AGENT_BLOB_MAX_GB=10
   ```

   建议在 HomePC 防火墙仅放行 Z2Pro 局域网 IP 访问 `8190/tcp`。

3. 配置 systemd 用户服务并启动（确保 `minimax-comfyui.service` 正常运行）：

   ```bash
   cp configs/systemd/minimax-gpu-agent.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now minimax-gpu-agent.service
   systemctl --user status minimax-gpu-agent.service
   ```

---

## 2. 构建并推送 `linux/arm64` 镜像到阿里云 ACR

1. 登录阿里云 ACR 个人版：

   ```bash
   docker login registry.cn-hangzhou.aliyuncs.com
   ```

2. 如 HomePC 尚未启用 ARM64 跨平台构建，先注册 binfmt：

   ```bash
   docker run --privileged --rm tonistiigi/binfmt --install arm64
   docker buildx create --use --name minimax-builder || true
   ```

3. 构建并推送：

   ```bash
   IMAGE_TAG=registry.cn-hangzhou.aliyuncs.com/<你的命名空间>/xiaoxiao-studio:step1 \
   PUSH=1 \
   bash scripts/build_nas_image.sh
   ```

---

## 3. 导出并校验 `/data` 迁移快照

在 HomePC 执行（导出过程中使用 `sqlite3.backup()`，可安全在线导出；若希望资产完全静止，可短暂停止旧 `minimax-web.service`）：

```bash
uv run python scripts/export_nas_data.py --export /tmp/nas-data-export
uv run python scripts/export_nas_data.py --verify /tmp/nas-data-export
```

导出脚本会：
- 备份 `mobile.sqlite3` 并执行完整性校验；
- 复制 `ComfyUI/{input,output}/minimax-mobile` 到 `assets/{input,output}`；
- 复制 `.mobile-data/{productions,models}`（如存在）；
- 生成仅含 `MOBILE_PASSWORD` 与 LLM/OpenRouter 配置的 `.env.local`（剥离 HomePC 专属路径与 `GPU_AGENT_TOKEN`）；
- 生成 `manifest.sha256.json`。

将 `/tmp/nas-data-export` 拷贝至极空间 Z2Pro 本地存储目录（如 `/zfsv3/.../xiaoxiao-studio/data`，**勿用 SMB/NFS 远程挂载**），并再次核对校验清单。

---

## 4. 在极空间 Z2Pro 部署容器

1. 将 `deploy/docker-compose.yml` 与复制修改后的 `deploy/.env.nas` 放到 Z2Pro：
   - `MINIMAX_NAS_IMAGE`：步骤 2 推送的 ACR 镜像地址；
   - `MINIMAX_NAS_DATA_PATH`：步骤 3 拷贝的数据目录；
   - `MOBILE_ALLOWED_HOSTS`：极空间 HTTPS 转发域名 + Z2Pro 局域网 IP（逗号分隔，不含协议与端口）；
   - `GPU_AGENT_URL`：`http://<HomePC局域网IP>:8190`；
   - `GPU_AGENT_TOKEN`：步骤 1 在 HomePC `.env.local` 生成的令牌。
2. 在极空间 Docker Compose 中启动服务。
3. 在极空间远程访问中将 HTTPS 域名转发到容器的 `8189` 端口。

---

## 5. 上线验收清单

1. 通过极空间 HTTPS 域名打开网站并登录；
2. 检查顶部状态显示 `HomePC RTX 4090 已连接`，展开 `GPU · ...` 可见算力节点信息与显存状态；
3. 按项目开发规范，在浏览器 DevTools 执行：
   ```js
   sessionStorage.setItem("minimax.origin", "development");
   location.reload();
   ```
   确认页面进入开发模式后，测试：上传图片 → 生图（如 Z-Image）→ 图生视频或对口型 → 历史查看与下载 → 音频工具离线转换；
4. 检查持续口播、数字人对话、实时语音通话入口显示「当前为远程算力模式，将在下一阶段接入」，且旧历史记录/录音仍可正常回看和下载；
5. 验收结束后删除测试任务，并清除开发模式标记：
   ```js
   sessionStorage.removeItem("minimax.origin");
   location.reload();
   ```
6. 确认 HomePC 上原有的 `minimax-web.service` 停用前无并发双写（同一份数据迁到 Z2Pro 后，只由 Z2Pro 容器作为唯一主站写入真源）。
