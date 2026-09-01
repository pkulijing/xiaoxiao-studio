# 开发总结：生图工作流（文生图 + 图生图）

## 开发项背景

前两轮把 MiniMax H3 在 4090 上跑通了：第 0 轮跑通量化权重产出首个带音轨的视频，
第 1 轮在 ComfyUI 界面里跑通 T2V / I2V / R2V 三条链路 + SeedVR2 超分，定档
1024×576 → 精确 1920×1080。

**但 I2V 的「那张输入图从哪来」一直是空的。** 第 1 轮验证 I2V 用的首帧是从 T2V 产物里抽的
——链路证明通了，却绕一圈又回到 T2V 的画质水平，没有引入任何新的画质来源。

而「先生成一张图、再从图出发生成视频」是视频生成里的既定分工。学术上的代表是 MicroCinema
的 divide-and-conquer 分解：复用已经很强的文生图模型产出画面，让视频模型
「allocate less focus to fine-grained appearance details, prioritizing the efficient
learning of motion dynamics」。本轮就是把这条链路的上游补齐。

---

## 实现方案

### 调研：先证伪，再选型

用户的问题是「市面上大家一般怎么做」。搜索返回的基本都是互相抄的 SEO 博客，无一手数据。
真正的硬材料在本机——ComfyUI v0.30.0 自带的模板索引，**493 条模板**，每条带
`usage` / `date` / `openSource` / `size` / `vram` 字段。

**动手前先证伪了两个字段**，否则会照着错数据做设计：

| 字段 | 实证 | 结论 |
| --- | --- | --- |
| `vram` | 493 条里 **482 条与 `size` 完全相等**；拿本仓已有实测双向证伪——H3 T2V 标 56.9 GB 实测峰值 25.2 GB（标高了），SeedVR2 3B 标 4.0 GB 实测 13.7 GB（标低了） | 它是**下载体积**，不是显存预测 |
| `usage` | H3 三条模板取值全部恰好 `80000` | 存在人工置顶；其余条目形态像真实计数，但语义无文档（各分包内找过 README / schema，核心代码里 grep 也无消费方） |

梯队（按 `usage`，仅作相对参考）：文生图 **Z-Image-Turbo 14626 断层第一**（第二名 5916）；
图生图梯度平缓、无统治级选手。**闭源 API 侧编辑类热度普遍高于文生图**（Seedream edit 5333
vs t2i 2533），说明「图生图」不是文生图的附属品。

### 选型

**文生图 Z-Image-Turbo int8（阿里通义，6B S3-DiT 蒸馏版，8 NFE）+ 图生图
Qwen-Image-Edit-2511 int8（20B）。** Z-Image 家族**没有编辑模型**（全库只有 T2I、ControlNet
和一个 2K 放大器），所以图生图必须另找家族。

权重 7 个文件、43.15 GB，全走 ModelScope（逐仓 API 实查过存在性与体积）。
配套先执行了第 1 轮遗留的清理，删掉两份非 int8 的 H3 权重释放 36.65 GB。

**文本编码器是记录在案的例外**：这两个模型**根本没有 int8 文本编码器**（ModelScope 上只有
bf16 / fp8 / fp4 三档），官方 int8 模板指定的就是 fp8 那份。已写进 `CLAUDE.md` 并说明理由——
int8 的速度优势来自扩散主干 MLP 的 `linear_input_act` 算子融合，文本编码器不走那条路径，
收益不转移；两个**主干**仍是 `int8_convrot`，规则的实质被满足。

### 「图生图」不是一件事

用户中途追问：图生图模型是否等于图片编辑模型？取证后的答案是**不等于**。ComfyUI 自己的标签
体系就把它们并列：`Image Edit`(69) / `ControlNet`(13) / `Style Reference`(9) /
`Inpainting`(6) / `Style Transfer`(3) / `Character Reference`(2) / `Relight`(5) 等。

据此把本轮范围从「单图编辑」扩到「单图编辑 + 多图参考」，并实测了 Qwen-Image-Edit 的覆盖边界：

| 需求 | 结论 |
| --- | --- |
| 改衣服颜色这类局部内容 | ✅ 正中靶心 |
| A 的长相做出 B 的动作 | ✅ **已实测跑通**（双图参考，姿态取自第二张、画面取自第一张） |
| 照着一张梵高画改风格 | ⚠️ 能靠 prompt 近似，但那是 `Style Reference` 类模型的主场 |
| 只改选中区域、其余像素不动 | ❌ 它是**重生成**，构图会位移；要严格保留得走 Inpainting |

### 实测数据

全部 1024×576 / int8 / RTX 4090，未用任何降级参数、未触发 OOM：

| 环节 | 耗时 | 显存峰值 |
| --- | ---: | ---: |
| 文生图 Z-Image-Turbo（8 步） | **5.08 s** 冷启 / **1.05 s** 热 | 12827 MiB (52.2%) |
| 图生图 单图编辑（40 步） | 46.9 s | — |
| 图生图 双图参考（40 步） | 108.1 s | 23625 MiB (96.2%) |
| H3 I2V | 68.9 s | 23565 MiB (95.9%) |
| SeedVR2 超分 | 84.1 s | 13077 MiB (53%) |

两条完整链路端到端跑通，首帧一致性用 SSIM 硬验证：

| 链路 | 首帧 SSIM | 总耗时 |
| --- | ---: | ---: |
| 文生图 → I2V → 超分 | **0.9489** | 约 158 s |
| 文生图 → 图生图 → I2V → 超分 | **0.9149** | 约 205 s |

**对照组**：同 prompt、另一 seed 生成的另一张图 vs 同一首帧 = **0.4900**。这条对照才是判据的
价值所在——它证明这个数能区分「首帧真接上了」与「只是因为 prompt 相同而长得像」。

**生图比出视频快约 11 倍、显存只用一半**，这是「先定画面再让它动」值得绕的量化理由。

### 三个界面上的坑

1. **subgraph 的「提升 widget」覆盖内层同名 widget。** 改内层节点不生效，而界面上看不出异常。
   本轮撞了两次（改 latent height、改 I2V prompt，`graphToPrompt()` 里都是旧值）。
   判据：**以 `app.graphToPrompt().output` 为准**，那才是真正提交给后端的东西。
2. **`FluxKontextImageScale` 会悄悄改分辨率。** 它接在 `LoadImage` 之后，两个文本编码器与
   `VAEEncode` 全吃它的输出，于是 1024×576 进去、1392×752 出来，**宽高比也从 16:9 变了**。
   用 ComfyUI 原生的 bypass（`"mode": 4`）旁路掉，尺寸对齐且**快 36%**（像素少 44%）。
3. **`CLIPLoader` 的 `type` 填错不报错。** Z-Image 走 `lumina2`（它在 ComfyUI 里是 Lumina2 的
   子类，没有独立分支）、Qwen-Image-Edit 走 `qwen_image`、H3 走 `minimax`。

另外解开了一个看似矛盾的设计：Qwen-Image-Edit 模板里 Lightning **4 步** LoRA 与 KSampler
**40 步**并存——不是矛盾，是一个 `PrimitiveBoolean` 同时驱动「模型带不带 LoRA / 步数 / cfg」
三处的开关，默认走高质量那侧。

### 代码产物

| 文件 | 职责 |
| --- | --- |
| `scripts/download_image_models.sh` | 权重下载。只做 modelscope CLI 不管的编排（仓→目录映射、拍平 `split_files/`），**可重跑**（按拍平后的落点过滤，已有的跳过） |
| `scripts/_paths.sh` | 统一路径解析：**应用与权重取主 checkout、配置取当前树** |
| `src/minimax/first_frame_check.py` | `FirstFrameCheck`：抽首帧算 SSIM，把「I2V 静默退化成 T2V」做成带测试的判据 |
| `src/minimax/workflow_validator.py` | CLIPLoader 的 type 校验改为按文本编码器逐节点分派；补 `widget()` 在 `inputs` 缺失时的降级 |
| `configs/workflows/z_image_t2i.json` 等 3 份 | 文生图、单图编辑、多图参考 |
| `docs/2-…/生图选型调研.md` | 调研全文（含证伪过程与数据表） |
| `docs/2-…/UI操作记录.md` | 面向操作的手册 |

测试从 87 项增至 **145 项**（+1 skipped）。

---

## 局限性

- **一条已知盲区未修**：校验器看不见 subgraph 实例节点上的「提升 widget」。实例节点自带的
  `widgets_values` 才是生效值，而校验器展平出来的是内层节点。于是「只在实例层换了编码器、
  没动内层」这种改法，内层的 `clip_name` 与 `type` 仍自洽（都是旧值），校验会放行。
  **它与本仓 `CLAUDE.md` 教的操作方式直接冲突**——那里写的正是「要改实例节点」。
  按文档操作的人恰好落在盲区里。详见 `REVIEW.md`。
- **`usage` 语义无官方文档**（已找过），梯队排序只是相对参考；它也**只反映 ComfyUI 用户**，
  代表不了整个生图市场。
- **各模型画质没有横向实测**，选型完全基于热度与可行性，不含主观质量判断。
- **风格参考（Style Reference）整类未碰**——用户明确决定本轮不做。
- **多图只验证了两张**，`image3` 那一路未接；官方称 1～3 张为最佳区间。
- **图生图只跑了 40 步那侧**，Lightning 4 步分支已解析清楚但未实跑对比，
  「4 步 vs 40 步的画质 / 耗时差」仍是未测状态。
- **首帧 SSIM 的绝对值不可跨轮严格比较**：第 1 轮的 SSIM 是临时算的、实现未留存，
  与本轮 scikit-image 的标准实现是否同一变体无从核对。0.95 与 0.49 的差距足够大，
  判据的区分力不受影响。
- **两条低置信 review finding 明确不修**：`FirstFrameCheck` 调 ffmpeg 无 timeout；
  下载脚本的拍平步骤不在 modelscope 下载锁保护范围内。两者都需要并发或异常环境才触发。

---

## 后续 TODO

1. **补上校验器对「提升 widget」的解析**（见「局限性」第一条）——把 subgraph `inputs` 的顺序
   与实例 `widgets_values` 的顺序对应起来，解析出真正生效的值。这是本轮唯一一条
   「文档教的做法会绕过校验」的缺口。
2. **跑 Lightning 4 步分支**，与 40 步对比耗时与画质，决定日常默认用哪侧。
3. **试 Style Reference 一类**（Krea2 int8 的 style reference 约 19.4 GB，或 FLUX USO），
   把「给一张梵高画当风格参考」这条补上。
4. **接 `image3`**，试 1～3 张参考图的效果差异。
5. **Mage-Flow 作为压体积的候选**：微软 4B，T2I 与 Edit 同家族共享文本编码器与 VAE，
   两条链路合计仅 17.6 GB（对比本轮的 43 GB）。2026-07 才进模板库、`usage` 为 0，
   本轮因「代表不了市场做法」未选，但它是后续想压体积时的第一顺位。
6. **把校验器接进 pre-commit**（第 1 轮就提过，仍未做）——它现在还是个「想起来才跑」的工具。
7. H3 侧遗留未动：`ref_audios` 未试、时长上限未摸到、Sage Attention 未试。

---

## 可沉淀项

**1（跨项目资产，本轮未提 issue）· 「测试全绿，但测的是真实数据永远不会走的路径」。**

本轮 review 抓到的那条 bug 正是这个形态：给校验器加了「`clip_name` 被驱动就跳过」的闸门，
而真实工作流的 CLIPLoader **全部**是被驱动的形态，于是校验对每一份真实文件都失效——
**当时 136 项测试全绿**，因为手写 fixture 的 `clip_name_link` 全部留空，与真实数据的状态形态不符。

这与 `playbooks/python.md` §4 已有的「fixture 不要复用被测代码的同一套约定假设」是近亲但不同：
那条防的是**约定**（坐标系、单位、编码）双写；这条防的是 fixture 的**状态形态**
（哪些字段被驱动 / 为空 / 为默认值）与真实数据不符。

**落点建议**：对「有固定真实样本的校验器 / 解析器」，除了「正确样本应通过」，必须再加一条
**反向钉**的测试——**篡改真实样本，断言必须变红**。前者在校验整体失效时照样绿，
后者才证明校验真的在跑。本轮加上后立刻对 5 份工作流全红，一次钉住了失效范围。

（本轮经确认暂不提 issue，记录在此备查。）

**2（跨项目资产 → 已提 [claude-code-global#149](https://github.com/pkulijing/claude-code-global/issues/149)）· 运行中的 shell 脚本不可编辑。**

bash 按字节偏移惰性读取脚本，编辑一个正在跑的脚本会把它的执行位置错开，
表现为在半路报 `unexpected EOF while looking for matching '"'` 之类的语法错——
**而脚本本身语法完全正确**，`bash -n` 也过。本轮因此损失了一次 12 GB 的下载。

**落点建议**：`playbooks/shell.md` 补一条。判据简单：**脚本在后台跑着就别碰它**，
要改先停；确需并行迭代就复制一份跑（注意复制品的 `source` 相对路径会失效）。

**3（跨项目资产 → 已提 [claude-code-global#148](https://github.com/pkulijing/claude-code-global/issues/148)）· worktree 轮里「长驻服务读哪棵树的配置」——第 2 次遇到，且已有解法。**

第 1 轮的 SUMMARY 已把这条列为可沉淀项（当时的表现：在 worktree 里加了 `seedvr2:` 段，
ComfyUI 从主 checkout 起、读的是主树那份，权重在磁盘上却看不见）。本轮再次遇到，
并落地了解法：`scripts/_paths.sh` 做**分野**——

| | 取哪棵树 | 为什么 |
| --- | --- | --- |
| 外部应用、大体积资源 | 主 checkout | 体积巨大且与轮次无关，按 worktree 复制毫无道理 |
| 配置 | **当前树** | 在哪棵树改的配置就得在哪棵树生效 |

外加服务启动时**打印它实际读的配置路径**，把「读错了树」从静默变成一眼可见。

**落点建议**：`/start` 的 `references/worktree-create.md` 现在只覆盖了「gitignored 依赖缺失」
（node_modules / .env），补一条「已在别处运行的服务读着旧配置」，并给出上面这个分野模式
与 `git rev-parse --git-common-dir` 的两形态处理。

**4（仅记录，不够格提 issue）· 包装下载类 CLI 时，「已存在就跳过」要按最终落点判，不是按工具的中间路径。**

本轮的下载脚本把仓内的 `split_files/` 前缀拍平成 ComfyUI 的目录约定，而 modelscope 按仓内路径
判断文件是否已存在——拍平之后它认为文件不存在，整份重下。属 wrapper 的通用陷阱
（凡是「下载后重排落点」的包装都会撞），但目前只此一例，按判据不提 issue。
