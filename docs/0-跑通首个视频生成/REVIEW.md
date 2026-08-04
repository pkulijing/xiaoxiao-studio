# Round 0 提交前 review 留痕

编队：重档（`review-orchestrator` ×1 + `code-reviewer` ×4 + `code-reviewer-deep` ×1）。
升重档理由：`ComfyClient` 命中「跨进程 / 网络 / 容错（超时 / 部分失败 / 降级）」复杂特征。

## 第 1 轮

角度 ①②④ clean。角度③报 1 条、角度⑤（深审）报 7 条。

| # | 内容 | 置信 | 处置 |
| - | - | - | - |
| 角度③-1 | `ComfyClient` 是编排器却无 happy-path integration test（违反 `python.md` §3.7）；`test_smoke.py` 仍是模板占位符 | 85 | **已修**：替换 `test_smoke.py` 为端到端装配测试 |
| ⑤-F1 | `wait()` 轮询遇网络异常直接崩，任务孤儿化 | 90 | **已修**：失败计数重试 |
| ⑤-F2 | 服务端进程死亡 / 队列被清后静默死等 7200s | 85 | **已修**：查 `/queue` 判定任务是否真的消失 |
| ⑤-F3 | 超时与 Ctrl-C 均无取消路径，GPU 继续被占 | 80 | **已修**：两处均调 `interrupt(prompt_id)` |
| ⑤-F5 | 只捕 `HTTPError`，最高频的「服务没起」走裸 traceback | 95 | **已修**（但第 2 轮发现修得不彻底，见下） |
| ⑤-F6 | `t2v.py` 输出路径硬编码，与 `--output-directory` 透传冲突 | 75 | **顺手修**：`exists()` 不成立时只打印相对文件名 |
| ⑤-F4 | `submit` 非幂等，超时后重试会产生两个真实任务 | 70 | **未修**，低于置信闸，见「遗留」 |
| ⑤-F7 | `run_comfyui.sh` 无实例互斥，双实例抢 GPU | 60 | **未修**，低于置信闸，见「遗留」 |

**另有一条 reviewer 未报、修 F3 时核实 ComfyUI 源码发现的**：原 `interrupt()` 发不带 `prompt_id` 的空 payload，而 `server.py::post_interrupt` 在无 id 时执行**全局中断**（`nodes.interrupt_processing()`），会打断当时正在跑的任何任务。已改为一律带 `prompt_id` —— ComfyUI 带 id 时只中断匹配的运行中任务，不匹配则安全跳过。

## 第 2 轮（复审）

契约与装配角度 clean。深审角度**不 clean**，报 2 条，均已修：

### Finding 1（置信 92 · High）· 第 1 轮的 F1/F2/F5 修复实际无效

`except urllib.error.URLError` 接不住最典型的故障形态。urllib 的分层反直觉：只有 `h.request()` 阶段的 `OSError` 会被包成 `URLError`，**`getresponse()` 阶段的读超时与连接重置原样抛出**（`TimeoutError` / `ConnectionResetError`），响应体解析失败又是 `JSONDecodeError` —— 三者都不是 `URLError` 子类。

而 ComfyUI 加载 25 GB text encoder 时事件循环被同步占住，**连接是成功建立的**、只是收不到响应头，正好走 `TimeoutError` 那条路。这不是边缘情况，是首次跑通就必撞。

**测试为何没拦住**：`_url_error()` 只建模了 `ECONNREFUSED`（服务端已不在监听）——三条路径里唯一恰好被 `except URLError` 覆盖的形态。典型假绿，问题出在桩异常的类型选择不具代表性，与假时钟无关。

**修法**：新增 `ComfyUnavailable`，在 `_request` 内把 `OSError`（涵盖 `TimeoutError` / `ConnectionResetError` / `URLError`）与 `JSONDecodeError` 统一归一；`HTTPError` 抢在 `except OSError` 之前原样抛出（它是 `OSError` 子类，且 4xx 响应体是唯一的诊断信息）。上层三处 `except` 全改为 `ComfyUnavailable`。

**验证**（用与 reviewer 相同的方法，起真实假服务端）：

```
hang  -> ComfyUnavailable ✓  请求 /queue 失败：timed out
reset -> ComfyUnavailable ✓  请求 /queue 失败：[Errno 104] Connection reset by peer
junk  -> ComfyUnavailable ✓  /queue 返回的不是 JSON：b'<html>not json</html>'
```

### Finding 2（置信 80 · Low）· 假时钟污染全局 `time` 模块

`monkeypatch.setattr("minimax.comfy_client.time.time", …)` 在最后一个点处切分，先取到 **stdlib `time` 模块本身**再往它身上写，等于冻结全进程时钟（波及 pytest-timeout、xdist、日志时间戳），且 fixture docstring 把它描述成局部替换会误导后来者。

**修法**：`comfy_client` 改用 `from time import monotonic, sleep`（顺带把 deadline 从 wall clock 换成 `monotonic`，不受 NTP 回拨影响），测试改 patch `minimax.comfy_client.monotonic` / `.sleep` 这两个**模块内名字绑定**。新增 `test_fake_clock_does_not_leak_into_stdlib` 钉死作用域。

### 深审确认无问题的风险点

- **`_looks_vanished` 不存在误判窗口**：`execution.py::task_done()` 在同一把 mutex 内完成 `currently_running.pop()` 与写 history，不存在「已出队列、未进 history」的可观测中间态。
- **队列项解析无假阳性**：`prompt_id in item` 是列表逐元素相等比较，不递归进 index 2 的 prompt dict。
- **queue 查询失败不计入 `failures`**：只有「history 成功但 queue 失败」的偏态故障会拖到超时，未达阈值。

## 遗留（本轮刻意不修）

低于置信闸（< 80）或经权衡认为不值得，记此备查：

1. **`submit` 非幂等**（⑤-F4，置信 70）：网络超时后用户重试可能产生两份任务，且第一份的 `prompt_id` 从未打印过、无法关联。修复需引入 `client_id` + 提交前查队列，复杂度与收益不匹配。**缓解**：F5 修复后，submit 超时会给出明确错误信息而非裸 traceback，用户至少知道发生了什么。
2. **`run_comfyui.sh` 无实例互斥**（⑤-F7，置信 60）：默认端口冲突时 aiohttp 会 bind 失败自保；只有显式 `--port` 起第二个实例才会双实例抢 GPU。
3. **ComfyUI 上游 `/interrupt` 的 TOCTOU**（深审附带提示）：`get_current_queue()` 取快照后释放锁，再在锁外 `interrupt_processing()`，微秒级窗口内可能中断到后继任务。**属上游问题，不在本 diff 范围**；上游已有原子版 `interrupt_if_running()` 但 `server.py` 未调用。
4. **连按两次 Ctrl-C 的退出码**（深审附带提示）：`interrupt()` 用 `contextlib.suppress(Exception)` 接不住 `KeyboardInterrupt`（`BaseException`），第二次 Ctrl-C 会在打印提示后仍抛 traceback、退出码非 130。严重度琐碎。

## 收敛状态

三要素并闸：

- **闸 A（运行验证）**：62 项单测全绿、`ruff check` clean、真实 happy-path 两次跑通（12s / 15s 各出一个带音轨的视频）。
- **闸 B（无高置信 correctness finding）**：两轮报出的高置信项全部已修，且 Finding 1 的修复用独立探针（真实假服务端）验证有效。
- **闸 C（已定前提未被重复质疑）**：满足。

**未跑第 3 轮独立复审** —— 已用满 skill 规定的 2 轮自动修复上限。第 2 轮的修复未经独立 context 复核，但已用与 reviewer 相同的方法（起真实假服务端观察异常类型）独立验证，证据见上方 Finding 1。按「留痕放行」处理。
