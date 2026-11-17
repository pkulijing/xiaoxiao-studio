# 实施计划

## 目标与工作树

让用户从项目网站获取像素幻想Lab通过夸克分享的学习资料，并让 Coding Agent 能读取已下载的说明、工作流等内容。

用户最终明确主要目标是供 Coding Agent 读取资料、参考开发思路；网站入口不属于原本意图，已实现部分同意保留。接入与资料读取已验证，后续不扩大产品功能。

- 工作树：`/home/jing/Developer/minimax/.worktrees/round45-quark-drive`
- 分支：`round45-quark-drive`
- 主分支：`master`
- 状态：用户于2026-11-17回复“ok”确认实施；实现与验收结果见 SUMMARY.md。
- 仓库未配置 `origin`；`git fetch origin` 返回不存在远端。按本地文档、分支与其他工作树三源计算轮次，当前最大占用编号44。

## 核查依据与未验证项

- 本机 Node.js 为 v24.11.1，满足官方 README 的 Node.js >=16 要求。
- 现有网站为 FastAPI + React/TypeScript；`mobile_app.py` 已集中处理网站登录、同源与 CSRF 校验，新增接口沿用该边界。
- `App.tsx` 当前有创作和素材库视图；增加独立参考资料视图，资料文件使用独立存储与登记，不将 JSON/压缩包强行加入图片资产表。
- 官方文档说明分享详情、指定文件转存、目录浏览与下载已有原生命令，后端只补网站编排、状态持久化与响应转换。
- 官方 CLI 为 NDJSON 输出；命令返回零退出码不足以证明业务成功。查询可能分页，下载可能部分成功；按实际命令完整契约判断。
- 尚未实测账号授权、分享目录可读性和真实文件下载；这些都是实施阶段验收项，不据文档声称已跑通。

官方资料（2026-11-17核查）：

- [官方帮助](https://www.quark.cn/documents/help/quark-drive-skill)
- [官方仓库](https://github.com/quark-clouddrive/quarkclouddrive_offical)
- [授权](https://github.com/quark-clouddrive/quarkclouddrive_offical/blob/main/skills/quarkclouddrive/references/auth.md)
- [分享](https://github.com/quark-clouddrive/quarkclouddrive_offical/blob/main/skills/quarkclouddrive/references/file-share.md)
- [转存](https://github.com/quark-clouddrive/quarkclouddrive_offical/blob/main/skills/quarkclouddrive/references/file-saveas.md)
- [目录与下载](https://github.com/quark-clouddrive/quarkclouddrive_offical/blob/main/skills/quarkclouddrive/references/file-ops.md)

## 实现步骤

1. 核查官方安装脚本的目标目录与副作用，安装官方 CLI；实测 `--help` 和未授权响应。记录实际版本、命令契约和授权状态存储位置。开发期固定已核实版本，更新与业务调用串行进行。
2. 通过官方 OAuth 或授权码完成用户授权。网站显示连接状态与可点击的官方授权入口；凭据留在服务端受保护位置，不进入仓库、浏览器持久化存储或日志。凭据存储遵从官方实际机制；项目配置使用 `.env.local` 与占位符 `.env.example`。
3. 新增小型 CLI 适配器，以参数数组调用白名单子命令，不通过 shell 拼接用户输入。处理 NDJSON、业务错误、结果 Artifact、分页、部分成功与超时；长任务可取消，关闭服务时回收子进程。写操作不盲目自动重试，结果未知时核对状态。
4. 新增参考资料服务与路由：查询分享目录、进入子目录、选择转存、浏览已转存目录、启动下载、查看任务与下载结果。来源和任务记录持久化，刷新后能回看。转存后使用服务端实际返回的目录与 FID，不臆造路径或复用分享 FID。
5. 在网站增加“参考资料”入口，提供账号连接、链接/提取码输入、目录导航、文件名/类型/大小、选中文件转存与下载、任务进度和错误提示；清楚区分云端转存成功与本地下载成功。显示官方返回的独立提示与会员限制。
6. 下载目录独立于模型和 ComfyUI；路径限定到资料存储根，文件名与 CLI 返回路径均校验。默认保留已有同名文件，归档来源及文件大小。下载完成文件可从网站取得；说明和工作流供后续分析，参考图片等素材是否导入现有资产库不作为首版前提。
7. 使用真实分享完成网站验收，读取其中适合本项目的小型资料，记录其内容与学习方向。更新 README、使用说明和 SUMMARY；按 `/review-loop` 与 `/commit` 完成已验证开发单元。

## 关键验收用例

可确定输入输出的逻辑先列用例、跑红，再实现：

- 未安装、未授权、授权过期、授权取消；未登录网站及 CSRF 错误不能调用夸克操作。
- 正常公开/带提取码链接，非法域名、畸形 URL、错误提取码、过期分享、空目录、嵌套目录与多页目录。
- NDJSON 包含进度、最终结果、完整 Artifact；协议损坏、业务非零码、缺少最终结果、进程失败及超时均准确报告。预览条数不能冒充完整列表。
- 选择转存只处理选中项；超时后避免重复提交。转存完成但本地下载尚未完成时不能报告下载成功。
- 单文件和多文件下载、部分失败、同名文件、路径逃逸、磁盘不足、取消与服务退出；失败任务不能暴露临时文件为成功结果。
- 网站刷新保留来源和历史，文件结果可实际下载；窄屏目录与任务展示可操作。
- 使用像素幻想Lab的真实链接，从网站实际入口完成授权状态检查、目录浏览、选择转存、至少一个小文件下载及内容核对。

若用户未提供真实链接或尚未完成账号授权，独立测试和界面工作可先进行；真实主流程保持未验收，不标记整轮完成。若官方授权或核心命令不可用，记录实际错误和影响，再讨论替代路线，不静默改用 Cookie 方案。
