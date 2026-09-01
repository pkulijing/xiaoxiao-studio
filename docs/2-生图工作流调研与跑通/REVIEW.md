# 提交前 review 记录

编队：重档（`review-orchestrator` ×1 + `code-reviewer` ×4 + `code-reviewer-deep` ×1），
两轮，独立 context。选重档的理由：本次改动含路径解析（错了会静默）、子进程失败处理、
跨 `scripts/` `src/` `configs/` 的装配，按「拿不准偏向升重档」走。

---

## 第 1 轮

### 报了什么

**高置信（92）· `src/minimax/workflow_validator.py` 的 CLIPLoader type 校验对所有真实工作流失效。**

本轮把该校验从「写死 `minimax`」改成「按文本编码器文件名逐节点判定」时，顺手加了一个闸门：
`clip_name` 若被上游 link 驱动，就把 `expected` 置 `None`、整条校验短路。出发点是
「被驱动的 widget 是过期死值，据它推断会推到别人头上」。

问题在于**真实工作流的 CLIPLoader 全都是这个形态**——官方模板把 loader 收在 subgraph 里，
`clip_name` 一律由 subgraph 的输入口驱动，而 `type` 是内层节点自己的值。实测三份文件：

| 工作流 | clip_name driven | type driven |
| --- | --- | --- |
| `minimax_h3_t2v.json` | ✅ | ❌ |
| `z_image_t2i.json` | ✅ | ❌ |
| `qwen_image_edit_i2i.json` | ✅ | ❌ |

于是 `expected` 恒为 `None`，这条校验**对每一份真实文件都不生效**。

**而当时 136 项测试全绿。** 因为手写 fixture 的 `clip_name_link` 全部留空，测的是一条
真实工作流永远不会走的路径；新加的 `TestRealWorkflows` 只断言「正确的文件应通过」——
校验整个失效时它照样绿。

其余角度（缺陷定向扫描、项目规范合规、git 历史上下文）clean。
`code-reviewer-deep` 另给 4 条 60/50/55/65 分的 finding，均低于 80 阈值。

### 怎么修

去掉 `name_driven` 闸门。理由写进了代码注释：**推家族与查存在性是两回事**——
查存在性必须跳过被驱动的死值（它可能指向已删除的文件），而推家族只需知道
「这是哪一家的编码器」，一份模板属于哪个家族不会因为值过期而改变。

按 TDD 先补三条会红的测试：

- `test_driven_clip_name_still_checks_type` / `test_driven_clip_name_with_correct_type_passes`
  （fixture 级，`clip_name_link` 置为非空，对齐真实形态）；
- `test_wrong_clip_type_in_real_workflow_is_caught`（端到端级，**从相反方向钉**：
  把真实文件里的 `CLIPLoader.type` 篡改成 `stable_diffusion`，断言必须报出来）。

加上后对 5 份含 CLIPLoader 的工作流**全红**，证实了失效范围；改完全绿。

顺带修了 `code-reviewer-deep` 那条 60 分的 finding（不阻断，但它指向
`FirstFrameCheck` 模块存在的意义本身）：`check_video` 把首帧固定抽到
`work_dir/first_frame.png`，同一个 work_dir 里比两段视频会静默覆盖。

---

## 第 2 轮（复审，范围收窄到两处修复）

角度 ①③④ clean，未发现修复引入的新问题，`referenced_weights()` 的既有行为未被误伤。

### 报了什么

**（80，阈值上）· 落点仍会碰撞。** 第 1 轮的修法用 `video.stem` 派生落点，只解决了
「文件名不同」这一类。`run_a/clip.mp4` 与 `run_b/clip.mp4`（同名不同目录）、
`clip.mp4` 与 `clip.mov`（同名不同扩展名）仍撞同一个落点。而那个方法的 docstring
写的是**无条件**断言「不会互相覆盖」——文档在说谎。

### 怎么修

落点改为由**视频的绝对路径**取 sha256 前 12 位派生，文件名里仍保留可读的 stem
便于人工回捞。测试扩到三类构造（文件名不同 / 同名不同目录 / 同名不同扩展名），
先红后绿。

---

## 未修但记录在案

**（72，低于阈值）· 校验器看不见 subgraph 实例节点上的「提升 widget」。**

实例节点自带一份 `widgets_values`，它覆盖内层同名 widget 且才是生效值；而校验器展平出来的
是内层节点，实例节点的 `type` 是个 uuid、进不了任何按节点类型分派的分支。于是
「只在实例层换了编码器、没动内层」这种改法，内层的 `clip_name` 与 `type` 仍自洽（都是旧值），
校验会放行，而实际提交给 ComfyUI 的是另一种组合。

**这条格外值得留意，因为它与本仓 `CLAUDE.md` 教的操作方式直接冲突**——那里写的正是
「改内层节点不生效，要改实例节点的 `widgets_values`」。按文档操作的人恰好落在校验器的盲区里。

当前 7 份工作流均自洽、未被触发。要堵住得把实例节点的提升值解析回内层
（subgraph 的 `inputs` 顺序 ↔ 实例的 `widgets_values` 顺序），已写进模块 docstring 的
「已知盲区」段与 `SUMMARY.md` 的后续 TODO。

**（50 / 55）· 另两条低置信项，本轮明确不修**：`FirstFrameCheck` 调 ffmpeg 无 timeout；
`download_image_models.sh` 的拍平步骤不在 modelscope 下载锁保护范围内，并发跑两次可能互删中间态。
两者都需要并发或异常环境才触发，本项目是单人单机顺序使用。

---

## 收敛

两轮跑满，第 2 轮的 ≥80 finding 已修完并有回归测试覆盖，**无遗留高置信 correctness 问题**。

运行验证（闸 A）：

- `uv run pytest tests/` → **145 passed, 1 skipped**（skip 是 `seedvr2_upscale_1080p.json` 没有
  CLIPLoader，属「用例在此文件无从构造」，非环境跳过）
- `uv run ruff check src/ tests/` → All checks passed
- 拿真实产物实跑：三段链路首帧 SSIM 0.9489、四段链路 0.9149，与修复前一致；
  多段视频的首帧落到互不相同的文件
- 7 份真实工作流经**现在真正生效的**校验器全部 0 issue

第 2 轮的修复未再起第 3 轮编队：改动是单个文件名派生函数，已被扩到三类构造的回归测试
覆盖，且其周边代码在第 2 轮已被四个角度判 clean。

**已知局限**：reviewer 与写这段 diff 的同为 Claude 模型家族，属同模型自审，
独立的是 context 而非模型。
