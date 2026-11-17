# 提交前审查

2026-11-17，重档 `/review-loop`，独立context。orchestrator与普通reviewer为配置规定的 `gpt-6.1-sol / medium`，深审为 `gpt-6-astra / medium`；受槽位限制分批，完整覆盖①契约、②缺陷、③规范、④历史、⑤并发生命周期。只读由任务书约束，不宣称工具强制只读或消除了同模型盲区；未降级。

## 首轮与修复

1. 删除Suno匹配素材后仍返回失效ID，准备脚本不能重建。先跑红态API集成测试，再修复状态过滤和脚本旧ID失效处理；真实删除→查询不返回旧字段→重新准备生成新素材ID通过。
2. 新增模型仍被命名成ACE-Step。三种新增模型与既有ACE对照先红后绿，按实际music_engine生成展示名和下载名。独立预览库已备份后重算本轮9条新增模型的27个输出名称，原ID、物理路径、分析引用保持不变；未修改正式库。
3. 评分保存允许重入，旧请求可能覆盖新值。deferred请求测试先红；加入同步在途保护、禁用评分项与保存按钮、finally释放，重复submit只发送一个请求。

## 运行验收发现及修复

连续播放六个暂停的长WAV后，第七个没有媒体响应、readyState0、networkState2；单条MiniMax在新context中可正常播放，排除了该文件不能解码的前提。对比播放器暂停时释放请求，重新播放恢复位置；单测先红后绿，修复后24次本地原始/匹配连续播放全部通过。

HeartCodec完整帧在180秒目标可输出180.08秒；先实际跑红，再仅给HeartMuLa放宽至180.1秒输出校验。其他语音模型上限不变。MiniMax44100Hz与错误32000Hz输入分支亦已覆盖。

## 复审与门禁

第二轮保留相同重档与全部五角度，仅核对修复及接壤改动。返回 `status=clean, findings=[]`。自然结束后无法重播的理论候选，经已知正确对照和真实浏览器重播排除，不据推演扩大修改。

- 后端全量：1320 passed、1 skipped（既有工作流没有CLIPLoader的变异用例）、1个既有Starlette/httpx弃用警告。
- 前端全量：219 passed，27个测试文件；lint、typecheck、build通过。
- Python项目完整ruff check通过；git diff --check通过。
- 真实网站入口提交12条，全部completed；24次本地播放、Suno播放、12图解码、206附件下载、390px无横向溢出通过。
- 独立预览使用已安装Playwright/Chromium新context。原Playwright MCP占用profile、node_repl模块导出不匹配的实际失败后使用该回退；未接管用户浏览器profile，不因此丢失真实浏览器验收。

review clean ✅。未遗留高置信正确性问题；真人听感评分和正式站合入状态不由代码审查代替。
