# 开发总结：在 ComfyUI 界面里跑通 H3 的生成与超分链路

## 开发项背景

第 0 轮把 H3 在 4090 上跑通了，但走的是 `scripts/t2v.py` → `ComfyClient` → `/prompt` API 的脚本路径。那条路解决的是「可复现」，代价是**整个图形界面等于没碰过**——工作流长什么样、节点怎么连、参数在哪改、subgraph 怎么展开，全不知道。同时只验证了 T2V 一种输入模式，分辨率停在 864×480，超分完全没碰。

本轮主目标是**熟悉 ComfyUI 的使用本身**，在界面里跑通三条链路：T2V、I2V、视频超分到 1080P。

## 实现方案

### 分辨率：需求逼出来的一条约束链

用户要求超分后是**标准 1920×1080**。顺着这个硬指标往回推，推翻了原计划里的分辨率设计：

1. **H3 生不出 1080 高度**——latent 按 `height // 16` 建、UI 步长 32，而 1080 / 16 = 67.5。**超分不是锦上添花，是拿到 1080P 的唯一途径。**
2. **第 0 轮的 864×480 是非标档**。它其实是官方模板 `ResolutionSelector` 默认值（16:9 + megapixels 0.4 + multiple 32）算出来的，宽高比 1.8 而非 1.7778。×2.25 落在 1944×1080，得裁 24 px。
3. 解「精确 16:9 且宽高均为 32 倍数」（W = 256k、H = 144k 且 144k % 32 == 0）只有三档：512×288 / **1024×576** / 1536×864。

选 1024×576：×1.875 精确落在 1920×1080，零裁剪。它比 864×480 多 42% 像素，而第 0 轮那档显存已占 96.6%——**实测下来没 OOM**（峰值 97.8%，未用任何降级参数）。

UI 里凑出这个档需要解一次方程：`ResolutionSelector` 是按「宽高比 + 百万像素」反算尺寸的，得填 **megapixels = 0.5625**（= 589,824 px）。步进档位上的 0.5 / 0.6 分别给出 960×544 和 1056×608，都不是能精确放大的档，**必须手输**。

### 三条链路实测

全部 1024×576 / 56 帧（2.33 s）/ 20 steps / int8：

| 链路 | 工作流                                         | 耗时   | 显存峰值          | 产物                         |
| ---- | ---------------------------------------------- | ------ | ----------------- | ---------------------------- |
| T2V  | `configs/workflows/minimax_h3_t2v.json`        | 56.5 s | 24024 MiB (97.8%) | 1024×576 + 32 kHz 立体声     |
| I2V  | `configs/workflows/minimax_h3_i2v.json`        | 56.5 s | 同量级            | 首帧与输入图 SSIM 0.94       |
| 超分 | `configs/workflows/seedvr2_upscale_1080p.json` | 83.9 s | 13077 MiB (53%)   | **精确 1920×1080**，音轨保留 |

串成完整流程：**T2V → 抽首帧 → I2V → SeedVR2 超分**。全程未用 `--lowvram` 等降级参数，未触发 OOM。

### 超分选型：SeedVR2

H3 自己**没有超分能力**（ComfyUI 的 H3 扩展只有 4 个节点，无 upscale 分支；H3-Regenerate-2K 未被支持）。ComfyUI v0.30.0 原生内置 SeedVR2（one-step 视频修复），模板与全部依赖节点齐备，**零 custom node**，只需下 3.96 GB 权重。

### nvfp4 悬案：了结，但结论是「不用它」

第 0 轮判断「4090 是 Ada 架构不支持 nvfp4」并写进了 `CLAUDE.md` 的硬规则，**但那个判断从未实测**——而它的出处（多份公开资料称 "NVFP4 requires Blackwell / RTX 50-series"）与官方模板默认就用 nvfp4 的事实相矛盾。

**实测：nvfp4 在 4090 上跑得通，画面完全正常。**

|          | nvfp4     | int8             |
| -------- | --------- | ---------------- |
| 耗时     | 57.4 s    | 56.5 s           |
| 显存峰值 | 23783 MiB | 24024 MiB        |
| 画质     | 正常      | 正常，无肉眼差异 |

**但最终仍定档 int8**（用户决策）：nvfp4 在这张卡上换不来收益——速度持平、画质无差异，而 int8 有实质优势（见下节）。nvfp4 的价值只剩两条：钉死了「Ada 不能用」是错的；留作未来冲更大分辨率时的降级手段。

`CLAUDE.md` 那条规则已从「一律不用」改写为「实测可跑但不用，附理由」。

### 为什么 int8 比 fp8 快 40%——找到机制了

第 0 轮实测 `int8_convrot` 1.07 s/it vs `fp8_scaled` 1.63 s/it，当时只留了一句推测「int8 可能有针对性优化的 kernel」。本轮查到了实据：

**不是位宽差异。** 两者都是真 8-bit——weight shape 都是 `[5376, 7168]`，没有 4-bit 打包（所以文件同为 ~20.96 GB）。`convrot` 也不是独立格式，权重内嵌的标记写着：

```json
int8_convrot → {"format": "int8_tensorwise", "convrot": true, "convrot_groupsize": 256}
fp8_scaled   → {"format": "float8_e4m3fn"}
```

**真正的原因是一个只对 INT8 生效的算子融合。** H3 的 MLP 在 `comfy/ldm/minimax/model.py:192`：

```python
return comfy.ops.linear_input_act(self.fc2, self.fc1(x), "swiglu")
```

而 `linear_input_act`（`comfy/ops.py`）第一件事就是检查 layout，不是 INT8 就掉头：

```python
if (... or weight._layout_cls != "TensorWiseINT8Layout" or ...):
    return linear(INPUT_ACT_EAGER[input_act](x))   # 退回：先算 swiglu 再 linear
```

ComfyUI 的注释说明了收益来源：INT8 linear 反正要量化输入，逐元素激活可以搭车挤进同一个 kernel，不必把全尺寸中间结果写进 HBM 再读回。**走 fp8 时每个 transformer block 都要多一次完整的 HBM 往返**，H3 层数多，逐层累积。

附带发现，`weight_scale` 的粒度也不同：int8 是 `[5376, 1]` **per-channel**，fp8 是 `[]` **per-tensor 标量**。这解释的是画质（也印证了「int8 运动伪影更少」的外部说法），不解释速度。

**边界**：机制可在代码中查证，但**未做隔离实验**（如强制关掉融合再跑），不能断言 40% 全部由它贡献——convrot 变换本身、per-channel scale 的访存模式都可能有份。

### 代码产物

| 文件                                | 职责                                      |
| ----------------------------------- | ----------------------------------------- |
| `src/minimax/workflow_validator.py` | `WorkflowValidator`：工作流 json 静态校验 |
| `tests/test_workflow_validator.py`  | 25 项单测（全量 87 passed）               |
| `configs/workflows/*.json`          | 三条链路的工作流，全部 int8 化            |
| `configs/extra_model_paths.yaml`    | 新增 `seedvr2:` 段                        |
| `docs/1-…/UI操作记录.md`            | **本轮主产物**：面向操作的界面使用手册    |

`WorkflowValidator` 按 TDD 写（先红后绿）。它校验的三条约束都对应真实踩过的坑，尤其是「权重引用散落三处」——正是本轮自己漏过的那次。

### 关于「用 UI」这个要求

作为 CLI agent 本无浏览器控制能力，中途安装了 Playwright MCP 解决。实际驱动方式是 `page.evaluate()` 调 ComfyUI 前端挂在 `window.app` 上的 API（`loadGraphData` / `graphToPrompt` / `queuePrompt` / `graph.serialize`）——**走的是前端真实状态机，不是绕过 UI 直打后端 `/prompt`**。工作流也是从前端 `serialize()` 导出的。

这条路的限制：`resize_type` 这类 **DynamicCombo 用脚本改不动**（切换会动态重建 widget 列表，直接改值并调 `onWidgetChanged` 会抛 `Cannot read properties of undefined`）。手点 UI 无此问题。超分因此改用等价的倍率方案（1.875）而非填死目标尺寸。

## 局限性

- ~~**只跑了 2.33 秒片段**。更长时长未试；显存峰值已 97.8%，加长很可能 OOM。~~
  **事后修正**：这个判断偏保守。追加轮实测 5.17 s 可跑（23204 MiB / 94.5%），日志里另有 8 s / 512×1152 与 8 s / 672×896 的成功记录（像素数同量级）。真正的上限仍未测到。见 `UI操作记录.md` §8。
- **超分只验证了 56 帧整段直出**，`trim_video` 分段路径没走过——长视频真需要分段时是未验证状态。
- **nvfp4 与 int8 的画质对比不充分**：2 秒低运动片段测不出「int8 运动伪影更少」这个外部说法，等于没验证过它。
- **int8 vs fp8 的 40% 差距未做隔离实验**（见上）。
- ~~**R2V（参考生视频）未碰**~~ → **追加轮已跑通**，见 `UI操作记录.md` §8 与 `configs/workflows/minimax_h3_r2v.json`。
  ~~仍未验证的是**参考视频**（`ref_videos`）这条输入~~ → **参考视频也已跑通**，见 §9：`LoadVideo → GetVideoComponents → ref_video_0` 三节点链，动作弧复刻的帧间差能量相关系数 r = 0.947。仍未验证的是 `ref_audios`（独立参考音频）这一路。
- **参考视频那次的音轨只验证到频谱层面**：输出是非静音的 32 kHz 立体声、频段分布与参考一致（低频主导、高频无乐音），但**没有实际听过**，「是不是真的复刻了风声 + 乌鸦叫」属未验证。
- **参考项之间会互相稀释，机制未摸清**：同一张画风参考图，§8 单独用时整只狐狸变蜡笔画，§9 加入参考视频后只有背景平涂、主体仍是写实。只观察到一例，没做变量隔离。
- **2K 重生成完全未涉及**（ComfyUI 尚不支持 H3-Regenerate-2K）。
- `WorkflowValidator` 的 length 校验**对官方模板实际不生效**：模板里 length 由 `ComfyMathExpression` 驱动，静态求值不了只能跳过。它只在有人手填字面值时才拦得住。
- 校验器未接进任何自动化（pre-commit / CI），要手动调用。

## 后续 TODO

1. **删掉非 int8 权重**（本轮明确决定，尚未执行）：
   | 待删 | 体积 |
   | - | - |
   | `MiniMax-H3/diffusion_models/minimax_h3_fl2va_pruned_fp8_scaled.safetensors` | 20.96 GB |
   | `MiniMax-H3/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | 15.69 GB |

   合计释放 **36.65 GB**。本仓三份工作流已全部 int8 化，删了不影响；但**从模板浏览器新拉的模板默认仍是 nvfp4**，每次都要手动改回——这是删除后的长期摩擦点。清理 json 时注意 nvfp4 藏在三处（widget 值、`properties.models`、说明文字）。

2. 摸本机时长上限（~~2.33 s → 5 s~~ 已到 8 s → 更长），顺便验证降级链 `--normalvram` → `--lowvram`。
3. ~~跑通 R2V~~ ✅ 已完成。~~剩下的是**参考视频**输入未验证~~ ✅ 参考视频也已跑通（§9，2.33 s 参考 + 2.33 s 生成，93.7% 显存）。**剩下 `ref_audios`（独立参考音频）未试**，以及「1024×576 下 5 s 生成 + 5 s 参考（约 40k token）到底过不过得去」这个上限没摸。
4. 把 `WorkflowValidator` 接进 pre-commit，否则它只是个「想起来才跑」的工具。
4b. **补 `WorkflowValidator.widget()` 的降级路径**：它靠节点的 `inputs` 数组定位命名 widget，而未经 UI 序列化的原始模板 json 没有该数组，于是把 `CLIPLoader.type` 误报成 `None`。`referenced_weights()` 对这种情况有降级全扫，`widget()` 没有——两者不一致。属误报（偏安全的方向），但会拦住合法输入。
5. 用官方 `VIDEO_PROMPT_WRITING_GUIDE` 建立 prompt 体系。
6. 试 Sage Attention（官方称提速约 2 倍）。

## 可沉淀项

**1（跨项目资产）· worktree 轮次里「服务从哪个 checkout 起」是个通用陷阱。**

本轮实际踩到：`seedvr2:` 段加在 worktree 的配置里，但 ComfyUI 从主 checkout 起，读的是主 checkout 那份，于是权重明明在磁盘上、下拉框却看不见，提交时报 `value_not_in_list`。

这不是 ComfyUI 特有的。凡是「**长驻服务 + 按脚本位置反推 REPO_ROOT 读配置**」的组合（各类推理框架、dev server、docker-compose），在 worktree 开发模式下都有同一个坑：改的是 worktree 的配置，跑的是主 checkout 的进程。`/start` 现有的 worktree 说明只覆盖了「gitignored 依赖缺失」（node_modules / .env），**没覆盖「已在别处运行的服务读着旧配置」**——后者更隐蔽，因为服务是好好跑着的，只是配置来自另一棵树。

**落点**：`/start` skill 的「worktree 创建」小节补一条——若本轮要改配置且有长驻服务消费它，服务必须从 worktree 内重启，并给排查命令（`ps -o args=` 看进程实际吃的配置路径）。

**2（仅记录，不够格提 issue）· `pkill -f "<pattern>"` 会匹配到执行它的那条 shell 自身。**

本轮 `pkill -f "ComfyUI/main.py"` 把自己的 shell 一起杀了（exit 144），导致同一条命令里后续的「重启服务」没执行到，而表面看进程还在（pgrep 匹配的又是自己）。

通用但太琐碎，且属于 shell 常识而非流程缺陷，按判据不提 issue，记在此处。真要沉淀的话落点是 `playbooks/shell.md`。

**3（仅记录）· 「不报错的错误」需要提交前硬校验。**

本轮最花时间的一次翻车：保存工作流后画布切回了另一条链路，没察觉就改参数重跑，结果 I2V 缺了 `first_frame` **安静地退化成 T2V**——不报错、正常跑完、产物看起来正常，只有首帧 SSIM 从 0.94 掉到 0.28 露了马脚，差点被误判成模型精度问题。

后来的做法是提交前在同一次调用里硬校验关键连线（`first_frame` 在不在、`clip_name` 对不对），不通过就不提交。这个「**对不报错的失败模式做提交前断言**」的模式可能通用，但目前只此一例，按判据（≥2 次或明显通用）不提 issue，先记着。
