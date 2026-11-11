# 模型与容器存储迁移计划

状态：用户于 2026-11-11 确认“rebase 一下代码，开始搞吧”，进入实施。最终执行范围以本节和《重新评估-2026-11-11》为准，下文统一迁入 1 TB 盘的初稿保留作背景。

## 已确认的执行决策

- 先将本轮分支 rebase 到本地 master，保全原有文档并打备份 tag，不推送、不提前合入未完成代码。
- 项目 models、ComfyUI models、适合普通文件语义的下载缓存迁往现有 2 TB NTFS 盘；已在 2 TB 盘的 HF、ModelScope 缓存保持原位。
- 闲置 J.ZAO SSD（序列号 MJH305T000789）经健康与内容核验后将现有分区格式化为 ext4，固定挂载于 /srv/ai-storage，承接 Docker、隔离环境、展开包缓存和编译缓存。
- 优先保留原路径，通过持久 bind mount 保持各开发树、现有应用和绝对路径兼容。运行环境与展开缓存按同一批次保留硬链接；不在迁移中合并依赖版本。
- 明确分开只读预检、在线预复制、停写校验、切换、验收和源副本清理。数据盘未实际挂载时拒绝复制和切换；校验失败不删除源。
- 正式切换前检查活跃下载和推理，停服范围按实际服务归属记录；不得用宽泛进程名杀进程。
- 若 sudo 仍需交互密码，先自主完成脚本、沙盘测试、独立 review 和可行的预复制，再交付一条本机执行命令。密码仅在本机终端输入，不能经聊天传递。
- SMART 与目标分区内容核验在格式化前执行。发现未知文件、健康异常或设备身份不符即停止；不把格式化授权扩展到其他盘。
- 现有业务及用户要求保留的数据保持完整；MuseTalk 的退役状态按最新主分支核对，不使用过期清单直接删除。

## 一、实测现状

2026 年 10 月 30 日在宿主环境核对：

| 对象 | 当前状态 |
| --- | --- |
| Linux 系统分区 | `/dev/nvme0n1p6`，ext4，469 GiB，总已用约 376 GiB，可用约 70 GiB，使用率 85% |
| 拟使用的返修盘 | J.ZAO QL SERIES 1TB SSD，序列号 `MJH305T000789`，当前 `/dev/nvme2n1`，容量约 954 GiB |
| 返修盘分区 | `/dev/nvme2n1p1`，NTFS，UUID `E6205E35205E0D45`，当前挂载 `/media/jing/E6205E35205E0D45`，可用约 952 GiB；顶层仅见 `$RECYCLE.BIN` 与 `System Volume Information`，不将此等同于已完成全盘内容审计 |
| 其他数据盘 | 约 1.9 TiB 的 HYV2TBX4_EF_，挂载 `/mnt/1C46F5D146F5ABA0`；不格式化 |
| 本项目权重 | `/home/jing/Developer/minimax/models` 约 129 GiB，位于系统盘 |
| ComfyUI 自带权重 | `third_party/ComfyUI/models` 约 1.8 GiB，含 InsightFace 等，位于系统盘 |
| 当前 HF 缓存 | `HF_HOME=/mnt/1C46F5D146F5ABA0/huggingface`，约 15 GiB |
| 当前 ModelScope 缓存 | `MODELSCOPE_CACHE=/mnt/1C46F5D146F5ABA0/modelscope`，约 21 GiB |
| 系统盘默认缓存 | `~/.cache/huggingface` 约 4 KiB，`~/.cache/modelscope` 约 2.1 GiB；与数据盘缓存不是同一个目录 |
| 缓存配置来源 | `/home/jing/.zshrc:107` 定义 `DATA_DISK_ROOT`，118、119 行分别设置 `HF_HOME`、`MODELSCOPE_CACHE` |
| Docker | 服务端 28.1.1，客户端 20.10.22；经典 `overlay2`，`DockerRootDir=/var/lib/docker` |
| Docker 资产 | 17 个镜像，统计约 7.146 GB；16 个容器，其中 11 个运行中；2 个本地卷约 4.845 GB。此为 Docker 统计口径，不等于目录实际占用 |
| Docker 业务 | Supabase 数据库与存储使用本地卷；存在指向其他项目的 bind mount，需原样保留 |

结论：存储目前分散在系统盘和 2 TB 盘。迁移项目权重是释放系统盘的主要来源；统一 HF、ModelScope 缓存还需迁移 2 TB 盘上的现有内容。

### 检查命令与依据

已执行 `lsblk -e 7 -o NAME,PATH,SIZE,FSTYPE,MOUNTPOINTS,MODEL,SERIAL`、`df -hT`、目标盘目录列举、上述目录的 `du -sh`、缓存环境变量检查，以及 `.zshrc` 的定向检索。

Docker 已执行 `docker version`、`docker info`、`docker system df`、`docker ps -a`、全部容器 Mounts 检查，以及 `systemctl show docker.service -p ExecStart`。启动命令未显式设置 data-root。

`sudo -n smartctl -a /dev/nvme2n1`、读取 Docker 配置及 root 目录容量均返回 `sudo: a password is required`；磁盘健康、root 配置内容和物理容量尚未完成核验。不能据权限受限时 `du` 的 4 KiB 输出判断 Docker 目录为空。

当前仓库没有 remote，`git fetch origin` 实际失败并报告 origin 不是仓库。按 `/start` 的本地三源编号，新建 `round8-storage-migration`；现有第 5、6 轮 worktree 与主树未提交内容保持独立。

## 二、建议方案

### 1. 磁盘与目录

对序列号 `MJH305T000789` 对应的盘核对健康状态、分区与完整文件清单。确认与计划一致且无应保留数据后，卸载现有 NTFS 分区，将分区格式化为 ext4，标签建议 `ai-storage`。使用稳定设备路径 `/dev/disk/by-id/nvme-J.ZAO_QL_SERIES_1TB_SSD_MJH305T000789-part1` 定位，并交叉核对所属整盘序列号与容量；执行时不能仅凭 nvme 编号。

通过新文件系统 UUID 固定挂载到 `/srv/ai-storage`。不需要重建现有单分区表。格式化前保存旧分区信息与清单；这些记录不能恢复已格式化文件内容。健康检查出现介质错误等异常时停止，不把返修盘身份当作健康保证。

建议目录：

| 目标目录 | 用途 |
| --- | --- |
| `/srv/ai-storage/models/minimax` | 项目现有 129 GiB 权重 |
| `/srv/ai-storage/models/comfyui` | ComfyUI 自带模型目录 |
| `/srv/ai-storage/cache/huggingface` | 数据盘上当前 HF_HOME 的内容 |
| `/srv/ai-storage/cache/modelscope` | 数据盘上当前 MODELSCOPE_CACHE 的内容 |
| `/srv/ai-storage/cache/legacy-huggingface` | 系统盘默认 HF 目录，先独立保存 |
| `/srv/ai-storage/cache/legacy-modelscope` | 系统盘默认 ModelScope 目录，先独立保存 |
| `/srv/ai-storage/docker` | Docker data-root，root 管理 |

不同来源的缓存可能存在路径、版本和凭据差异，不直接覆盖合并。保留原有权限，HF 凭据不输出到日志或提交。

### 2. 模型和缓存路径

- 项目 `models/` 与 ComfyUI `models/` 使用 bind mount 映射到原位置，保留 ComfyUI extra_model_paths 和各工作树既有路径。项目规则禁止为 ComfyUI 权重重造软链树，采用目录挂载兼容。
- 将 `.zshrc` 的 HF、ModelScope 两项显式改为新路径；不整体修改 `DATA_DISK_ROOT`，避免影响该变量的其他使用者。
- 原 2 TB 盘缓存目录保留兼容入口，供未重启的进程或旧配置使用；默认缓存目录也分别映射其迁移后的目录，避免未加载 shell 配置的应用回写系统盘。执行前检查在用进程，停写后再切换。
- 说明显式 `local_dir`、`cache_dir` 优先级：改缓存变量不能自动迁移项目权重，也不能覆盖任意应用指定的输出目录。项目下载脚本 `download_image_models.sh:72` 明确传入 `--local-dir`。
- 需要使用新环境的长驻服务和终端在切换后重启。系统服务按实际启动方式配置环境，不能假定它们读取 `.zshrc`。

### 3. Docker

确认仍为经典 overlay2 后，备份并合并 `/etc/docker/daemon.json` 的 `data-root` 为 `/srv/ai-storage/docker`，保留原镜像源、runtime 等全部其他配置。执行阶段先取得原配置并检查冲突，不覆盖整份配置。

记录原来运行的容器、健康状态、镜像 ID、卷名、挂载及重启策略；为 Supabase 数据库建立可验证的逻辑备份，并记录其恢复方式。优雅停止业务容器、Docker 服务及 socket，确认无剩余写入，再复制 Docker 目录。containerd 是否需要停服以实际占用者为准，避免干扰独立服务。

使用保留硬链接、权限、ACL、扩展属性、数字 UID/GID 的复制方式；停写后完成最后同步和校验。恢复时只启动迁移前运行的容器，不把原先停止的容器全部启动。外部 bind mount 保持不变。

给 Docker 配置挂载依赖，数据盘未挂载时拒绝启动，避免在系统盘创建空数据目录。本机目前为 overlay2，不迁移独立 containerd 数据；若执行时已切换 containerd image store，暂停更新计划。

### 4. 启动与缺盘保护

挂载定义以 UUID 为准；模型目录和缓存映射显式依赖数据盘挂载，应用服务显式依赖实际使用的挂载。采用允许系统继续启动、应用因缺盘而失败的策略。底层空挂载点由 root 管理且普通用户不可写，迁移入口同时验证实际挂载设备 UUID，防止普通目录被误认为数据盘。

读取本机 systemd/fstab 手册核对依赖语义，并在临时配置中验证后再安装。挂载、服务配置使用系统解析器验证。非必要不重启整机；完成在线验证后安排重启验收，不自行中断当前桌面会话。

## 三、执行顺序与回滚

1. 用户确认本计划、目标盘身份及 Supabase 短暂停服安排。
2. 先写沙盘测试，再实现分阶段、失败即停的迁移脚本；默认仅检查，格式化和清理必须是明确阶段。脚本先校验设备、挂载及权限，不能失败后继续写盘。
3. 取得 sudo 权限，备份系统配置、数据库、资产清单，核验硬盘健康和内容；任何与计划不符的情况停止报告。
4. 格式化、按 UUID 挂载并创建各自权限的目录。
5. 预复制模型与缓存；停掉下载、推理等写入者后完成最终同步，保留链接结构及元数据，做校验和检查。
6. 模型与缓存逐组切换并验收。旧目录重命名保留，不能直接让新挂载遮住旧数据而误报释放空间。
7. 按上述停服顺序迁移 Docker、修改配置并恢复业务；验收镜像、卷、容器和数据库。
8. 验收通过后清理本轮明确列出的旧副本，释放系统盘空间。先清理可重新下载的模型副本；Docker 旧目录至少保留到重启验收。保留期造成的空间占用要在报告中说明。
9. 记录实际释放容量、新盘占用、挂载 UUID、验证结果和后续维护方法，完成 SUMMARY.md。

回滚：旧副本尚在时，停止相关进程，卸载兼容映射、恢复旧目录与配置后再启动。Docker 恢复前必须考虑切换后新增的数据：新盘启动的数据库若已有写入，不能直接启动旧卷冒充无损回滚；需停写后反向同步一致数据或恢复备份。旧副本清理后不再承诺即时回滚，模型可从新盘复制回来，数据库按备份恢复。

## 四、测试与验收

### 沙盘用例（先红后绿）

- 目标序列号不匹配、目标是系统盘、容量异常、存在未知数据、健康异常时，格式化命令调用次数为零。
- 数据盘未挂载、UUID 不匹配或 sudo 失败时，不复制、不修改配置、不创建伪成功状态。
- 使用临时目录和命令桩模拟复制失败、挂载失败、配置校验失败、Docker 启动失败，均应非零退出并保留旧副本。
- 显式模拟不同 HOME、locale 和路径存在性，测试不读真实用户配置、不联网、不接触真实块设备。
- 复制验证包含软链、硬链及权限；root 专属属性另在受控真机目录验证。配置生成物交给对应解析器验证，Docker 配置合并保留无关键。
- 重跑不会再次格式化已迁移数据盘，不覆盖备份、不重复追加挂载项。

### 真机验收

- `findmnt` 与 `df` 确认模型、缓存、Docker 路径的底层设备确为新 UUID；用小文件验证写入位置和权限，之后清理。
- 停写后用带 checksum 的 dry-run 比对内容，检查复制退出码、文件数量、总字节和链接结构；校验通过前不清理源。
- 本机 SDK/CLI 确认缓存解析结果，复用一个已有缓存模型，并执行一次受控的小文件下载，观察实际落盘；不能只看环境变量。
- ComfyUI 能枚举原有权重，执行一份已有的小型生图工作流，结果可读。
- Docker Root Dir 变更，原镜像 ID 和卷保持；原先 11 个运行中容器恢复到预期状态；Supabase 数据库可查询，存储卷文件可读。
- 重启验收前明确告知停机影响；验收挂载与服务依赖后清理 Docker 旧副本。

## 五、权限、影响与待确认

- 拟格式化的是 J.ZAO 1 TB SSD、序列号 `MJH305T000789`，不操作 ZHITAI 系统盘或 HYV 2 TB 数据盘的分区。
- 目标盘会专用于 Linux 存储。执行计划包含 Supabase 等 Docker 服务的短暂停服。
- 当前 sudo 需要密码。计划确认后先完成可审阅脚本和测试；实际特权阶段由用户在自己的终端输入密码执行短命令，不在聊天中提供密码。
- 预计可从系统盘释放约 130 GiB 以上的模型空间，Docker 另计；HF、ModelScope 数据盘缓存迁移释放的是原 2 TB 盘空间。最终以 df 差值为准。
- 本方案迁移运行数据而不迁移 Git 仓库、虚拟环境及其他项目的 bind mount。

## 六、已核对的外部资料

- [Docker daemon 配置](https://docs.docker.com/engine/daemon/)：data-root 可指定 daemon 存储目录；containerd image store 的数据目录需单独配置。
- [Hugging Face 环境变量](https://huggingface.co/docs/huggingface_hub/main/package_reference/environment_variables)：HF_HOME 包含缓存及 token；HF_HUB_CACHE 等可单独覆盖，变量需在导入前设置。
- [ModelScope 上游源码](https://github.com/modelscope/modelscope/blob/master/modelscope/hub/utils/utils.py)：get_cache_dir 使用 MODELSCOPE_CACHE，缺省落 ~/.cache/modelscope/hub；本机 `.venv/lib/python3.12/site-packages/modelscope/hub/utils/utils.py:182` 已核对相同逻辑。

## 七、清理执行范围（2026-11-12）

用户继续授权清理旧副本，并明确要求丢弃可重建的 npm 旧缓存。迁移后的 npm 索引虽有更新，仍可直接删除旧 `_cacache.storage-backup`，不反向覆盖新缓存。用户指出复制切换已完成 checksum，拒绝重复全量读取。其余 13 项通过 `--use-existing-verification` 复用已完成的切换校验；正式清理仍核对 UUID、bind 同一性、旧副本路径及已完成切换状态，单独登记 at-switch，不冒充当前重新扫描。默认未指定选项时仍严格比较内容。新增明确排除源路径参数，未登记排除项在任何删除前拒绝，排除项不改变迁移状态。npm 单独登记为可重建缓存丢弃，不冒充 checksum 已通过，其他路径不能借此跳过内容校验。用户已明确要求完成空间释放，不保留旧 Docker 大目录；这覆盖原方案的等待重启策略。使用 `cleanup --include-docker`：只在迁移记录 verified、新盘 UUID 匹配、本机 socket 的 DockerRootDir 和持久配置都指向新盘、旧目录类型正常且树内无挂载时，删除旧 `/var/lib/docker`。不停止当前容器，不重新复制或比较整个 Docker 内容；记录 cleaning/cleaned 以支持中断续清。重启验收另行安排，不作为旧副本清理的前置。

关键用例：主 cleanup 入口实际清理临时匹配副本，保留不匹配但明确排除的副本与原记录；重跑幂等；拼错排除项无任何删除；未排除差异项继续拒绝；其他 action 禁用清理参数。
