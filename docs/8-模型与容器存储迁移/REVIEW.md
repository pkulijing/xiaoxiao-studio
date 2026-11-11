# 提交前审查

## 编队与范围

对迁移模块、shell/Python 入口、测试及接壤配置采用重档两轮独立审查。每轮由 orchestrator 分批安排五个角度，普通角色使用配置中的 gpt-6.1-sol medium，深审使用 gpt-6-astra medium。独立 context 已保留；只读由任务书约束，未宣称工具强制只读。

角度为契约装配、缺陷扫描、项目规范、历史上下文、跨进程状态与资源生命周期。没有编队降级。审查过程未访问真实块设备或停启生产服务。

## 第一轮

发现七项高置信问题：在线预复制残留文件造成最终校验无法收敛；挂载点创建失败时原目录未恢复；root 配置父目录链接与路径 chown；Docker 重试覆盖原始运行清单；数据库未就绪即失败且不能续验；挂载生效后日志中断；备份清理中断后无法继续。

对应处理：停写最终同步与在线预复制分开；恢复原目录；配置通过 dirfd、O_NOFOLLOW、fd chown 与原子替换写入；保留最初 Docker 快照并禁止覆盖；对新盘 Docker 续验并轮询健康；修复已挂载状态；清理前记录校验证据及 cleaning 阶段。补充递归目标盘文件/目录清单与 SHA256 校验。

## 第二轮

发现三项高置信问题：已迁移 bind 卸载后，以空占位源做删除同步可能损坏唯一副本；持续 inode 耗尽使配置恢复先失败、原目录恢复未执行；耗时在线预复制后未在真正停服边界复核队列。

收尾修复：所有同步前检查已登记源与目标仍为同一文件系统对象，异常直接拒绝同步；异常恢复先 rename 还原源目录，仅在 fstab 已触及后才尝试回写；先关闭网站及独立入口，再在停止 ComfyUI 的边界复核队列，队列变忙时恢复入口并拒绝迁移。用户的 --idle 声明覆盖整个执行窗口，直接访问本地 ComfyUI 的客户端仍需由用户保持空闲。

## 运行验证

- 39 项迁移测试通过；覆盖真实 rsync 复制、checksum、跨目录硬链接、主 apply 编排、transient 单元恢复、格式化身份/内容/SMART 拒绝，以及切换、清理和 Docker 异常状态。
- 第二轮误删风险用真实 rsync 在临时目录中复现，修复前两项用例失败，修复后通过；持续 ENOSPC 同样先红后绿。
- 变异实际 UUID 判断与父目录 O_NOFOLLOW，守护测试出现 2 个失败；变异 Docker 快照保护，出现 1 个失败；变异已登记源挂载保护，出现 2 个失败。每次先逐字节保存实现，无论结果如何还原，最终 39 项全绿。
- ruff check、bash -n、git diff --check 通过；bind fstab 生成物经 findmnt 原生解析器验收，无错误或警告。
- 约 150 GiB 模型及约 20 GiB 下载缓存已完成真机预复制和 checksum 比对，不做源清理。
- 格式化、真实 bind 挂载、root 运行环境及 Docker 切换尚未执行，不能据沙盘测试宣称真机迁移验收完成。

## 两轮上限与放行

已达到自动 review 两轮上限，第二轮的三项问题已完成收尾修复并通过回归，当前已知未修 finding 为 0。收尾修复未再启动第三轮独立编队，按两轮上限留痕放行，不标为最终独立复审 clean。

Review: 2 轮未收敛，遗留 0 条 finding，见 docs/8-模型与容器存储迁移/REVIEW.md

## 设备树输出契约验证

设备查询使用 PATH 等显式列时，通过 `lsblk --json --tree` 保证父设备包含 children；不根据平铺数组推测父子关系。零分区、单分区和多分区三项回归覆盖原生命令随 --tree 分叉的返回形状：单分区进入后续健康检查，其他布局继续拒绝格式化。该回归已先红后绿，完整迁移测试共 42 项通过。

真实只读探针已验证磁盘身份、稳定分区路径、单分区布局及完整目标盘文件哈希匹配，明确止于需要 sudo 的 SMART 阶段，未执行卸载、格式化或挂载。

本次增量按默认档重新执行独立审查，①契约、②缺陷、③规范均为 clean。审查范围仅本次设备查询与回归用例，不替代初版收尾修复的既有覆盖限制。

## SMART 最小查询契约验证

用户执行只读诊断后，取得同一设备的两组原始结果：`smartctl -a -j` 返回 4，唯一错误为 `Read Self-test Log failed: Invalid Field in Command (0x002)`；`smartctl -H -A -i -j` 返回 0，身份匹配、健康通过、critical_warning=0、media_errors=0。使用后一组已实测可用的身份和核心健康查询，不在迁移中请求自检日志，不屏蔽非零退出状态。

设备命令异常保留原始 stdout/stderr 作为异常诊断，仍抛出原异常；诊断输出采用设备/挂载命令白名单，不回显数据库 dump 等任意命令 stdout。

新增回归先复现旧查询退出 4 和错误详情缺失，再验证正常核心健康、告警、介质错误、缺字段、异常状态及身份错误分支。完整测试 51 项通过。变异 JSON exit_status 拦截条件时对应测试实际变红，还原后全绿。

默认档①②③独立审查 clean。用户 root 诊断同时证明 sfdisk、数据盘挂载、Docker storage 查询和 daemon 配置校验均通过；真实 mkfs.ext4 参数和 blkid UUID 读取另在 64 MiB 临时镜像中通过。隔离挂载命名空间实际调用失败，返回 `unshare: write failed /proc/self/uid_map: Operation not permitted`，未以此宣称真实 bind 测试通过。

## Docker 健康验收与收尾入口

2026-11-12，真实迁移已将 Docker 切到 `/srv/ai-storage/docker`；原约两分钟的健康循环结束时，Supabase 依赖仍在冷启动。现场数据库日志有启动期拒绝连接，部分依赖容器多次重试，随后原 11 个运行容器全部恢复：10 个 healthy，1 个未配置 healthcheck。数据库 pg_isready 和只读 SQL 均通过。

健康等待改为单调时钟总期限，默认 600 秒，API 调用和暂停均受剩余时间约束；错误列出具体容器名、运行状态和健康状态。新增 `finalize-docker`：校验新盘 UUID、原路径映射及新 Docker Root Dir，核对原镜像/卷/运行集后补写 verified，不重新复制、格式化或显式发起容器 start/stop。

首轮重档发现仅 socket 活跃时 docker info 可触发 daemon 启动；现已在连接前核对 docker.service 必须 active。回归先红后绿，变异活跃判断和插入 docker start 命令均能使守护测试变红，还原后 56 项全绿。第二轮仍保留如下并发限制：

| 未收敛遗留 | 证据与触发条件 | 取舍 |
| --- | --- | --- |
| 活跃检查与后续 API 连接之间不存在跨 systemd/Docker 的原子互斥 | 管理员在 active 检查后停止 daemon、保留 docker.socket，后续连接可能通过 socket activation 唤醒 daemon；本机 Triggers=docker.service、dockerd -H fd:// 已核对 | 不为只验收入口新增停 socket、mask 或修改 daemon 配置等管理副作用。要求验收窗口无并发 daemon 管理操作；当前现场 daemon 持续 active，API 全部检查通过 |

已达到本增量两轮上限，保留此边界并留痕放行，不宣称绝对阻止外部管理员并发停服后的 socket 激活。

运行验证：56 项迁移测试通过；真实只读验收覆盖 14 个映射、11 个容器及数据库，只写临时状态。迁移后的四套 PyTorch 环境均导入成功，ComfyUI 实际生成 512×512 图片，三个 HTTP 入口均返回 200。摘要见 `assets/runtime-verification-20261112.json`。root 正式迁移记录的 verified 尚待用户执行补记。

Review: 2 轮未收敛，遗留 1 条 finding，见 docs/8-模型与容器存储迁移/REVIEW.md

## 明确保留变化缓存的清理范围

2026-11-12，npm 的一个 index-v5 文件在迁移后更新，新旧文件都是 2222 字节但 SHA256 不同。保留旧 npm 缓存副本，不覆盖正在使用的新缓存。新增 cleanup 专用 `--exclude-source`，未登记排除路径在任何删除前拒绝，明确排除的记录及副本均保持不变。其他项继续由正式清理入口核验挂载、同一性及 checksum 后删除；不额外重复执行全量预检。Docker 旧目录保持保留。

新增功能先红后绿；实际 rsync 临时目录通过 cleanup 主入口校验并删除匹配副本，保留不同的明确排除项，重跑幂等；未知排除项无删除，无排除时仍拒绝内容差异，其他 action 拒绝清理参数。60 项测试、ruff、系统 Python 参数入口、bash 语法和 diff 检查通过。

重档独立审查 clean：①②③④为 gpt-6.1-sol medium，⑤为 gpt-6-astra medium，完整五角度，无降级。只读由任务书约束，未宣称工具强制。此结论针对本次清理增量，不覆盖前文 Docker 已保留的并发边界。

## 按用户要求完成空间释放

用户明确要求丢弃可重建的 npm 旧缓存，并清理旧 Docker 大目录，不等待重启；同时反对复制切换后再次全量读取校验。新增本机固定 npm 缓存的丢弃策略，单独记录 cleanup_disposable_cache，不冒充新旧内容一致。`cleanup --include-docker --use-existing-verification` 复用 switch 完成 mounted 前必经的 checksum，单独记录 at-switch；仍核对 UUID、目标无链接、bind 同一性、备份路径和阶段。未指定复用选项时默认严格内容校验保留。

Docker 删除仅限已验收、当前本机 Unix socket 的 DockerRootDir 与持久配置均指新盘、UUID 匹配且旧树内无挂载的固定旧目录；不会停容器或扫描所有文件内容。清理记录独立保存 cleaning/cleaned，支持中断后续清。

重档第一轮唯一高置信 finding：cleaned 终态重跑时回退到 cleaning，中断后可能误把后来重建的目录当作旧副本续删。新增隔离回归先红后绿，cleaned 且旧路径不存在时直接返回、不再保存中间状态；路径重现仍拒绝。第二轮完整五角度 clean，①②③④为 gpt-6.1-sol medium、⑤为 gpt-6-astra medium，无降级，只读由任务书约束。

73 项迁移测试通过，包含真实 rsync 临时目录、默认严格校验、明确排除、npm 内容变化后丢弃、复用校验不调用 rsync、目标替换软链拒绝、旧 Docker 清理主入口、危险状态拒绝、中断恢复与终态幂等。ruff、bash 语法、系统 Python 入口和 diff 检查通过；真实主机只核对本机 Docker Root Dir、原生 findmnt JSON 与旧树无挂载，未执行删除。
