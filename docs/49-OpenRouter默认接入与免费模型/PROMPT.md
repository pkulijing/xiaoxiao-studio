# 第 49 轮：OpenRouter 默认接入与免费模型

## 背景

已在相邻独立项目 `/home/jing/Developer/openrouter-watch` 完成 OpenRouter 公开模型发现与变更跟踪 package，版本 `0.1.0`，提交 `c594e66`。该包提供 Python API 和 CLI，保守判断免费/匿名候选，支持快照与价格变化，已有 57 条测试和独立 review。MiniMax 本轮消费该包，把发现能力接到网站，并将现有 LLM 实际切换到 OpenRouter。

## 用户要求与已决事项

- 用户要求：「行，然后你在 Minimax 项目开一轮，把它用起来」。
- 用户补充：「当然是要切换呀，甚至我希望默认能用 open Router 那边的」，并选择加入模型试用与现有 LLM 切换。
- 默认策略已明确选择：「免费模型优先，失败回退付费 DeepSeek」。这授权了自动回退产生的 DeepSeek API 费用；实际模型、回退与可取得的费用信息必须能查看，不把付费结果标成免费。
- 用户尚未配置 OpenRouter API Key，刚注册账号。开发不能猜测或读取其他项目的凭据；计划提供已登录网站中的密钥输入，用户可在手机上填写，服务端保存到项目 `.env.local` 的 `OPENROUTER_API_KEY`，接口只返回配置状态。
- 独立 package 保持独立，不迁回 MiniMax，不复制重写候选分类与快照算法。

## 本轮交付

1. 网站新增可发现的「模型服务」入口，完成配置密钥、检查模型、查看免费/匿名候选、试用、选择默认策略的流程。
2. MiniMax 将 OpenRouter 作为新默认渠道，免费优先、付费 DeepSeek 回退。聊天、数字人/语音通话、持续口播、Prompt 优化、结果命名共用服务端选择逻辑。
3. 接入 `openrouter-watch`，手动刷新与服务运行期间每六小时自动检查，显示最近成功检查、失败原因、变化和候选能力。
4. 验证实际文本流、JSON 优化与图片优化；从网站实际入口验收，测试用途归为 development。

## 范围与现场

- 工作树：`/home/jing/Developer/minimax/.worktrees/round49-openrouter-llm`；分支：`round49-openrouter-llm`；基线：`3a4ea0572b3fb9232e6153ca038c7be4f2a2e5aa`。
- `origin` 未配置，实际 fetch 失败；轮次按当前 docs、本地分支与全部工作树三源并集取 49，不使用远端编号来源。
- 主目录已有 `models/.gitignore` 权限变化及 `.codex-attachments/`，本轮保全，不纳入提交。
- 不新建 ComfyUI 实例，不启动额外本地模型，不创建或发布远端 package。

## 待实施时完成的用户输入

用户在「模型服务」页面填写新建的 OpenRouter Key 后，才能验证真实推理和默认切换；未完成真实网站验收时不得把本轮标记为完成。无需用户在电脑上编辑文件，也不要求把密钥发在聊天里。
