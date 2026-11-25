# 两党共识 v2 重剪

> 读者：制作者与审片者 · 按用户最终制作决定完成65秒短片并核验真实交付
> 来源：用户附件 A_Bipartisan_Solution_v2_production.md 与本轮明确修订；本轮对话修订优先于附件

## 现状与目标
原工程位于主checkout的productions/bipartisan及productions/bipartisan-full，90秒初版、镜头资产、真人参考音和制作脚本均已找到，真实资产清单见productions/bipartisan-v2/inventory.json。保留v1，在同一原工程工作流制作v2：63–68秒、16:9、1920×1080、24fps、英文对白和简体中文字幕。本轮制作独立的65秒v2，不覆盖初版。

## 关键决策
- 故事只聚焦Canada。国内IDC受阻、民主党境外方案、总统否决、境内方案、国会否决、死锁、加拿大提案、双方宣布胜利和加拿大未被询问的信息保留。双主播各8秒，39–55秒；加拿大8秒与黑场2秒，55秒硬切BGM。前段过渡可按对白自然长度调整，不能先压缩新闻或尾梗。
- 人物首帧使用内置GPT图像工具，先验收再驱动视频。特朗普、佩洛西和两位主播保持可辨识的讽刺演绎，佩洛西采用2025年参考照片的近期外貌。六位角色首帧及电网和示威首帧已生成，准确prompt及引用参数存image-generation.json。示威牌经用户授权让图像模型直接写NO NEW DATA CENTERS，再检查视频中的文字稳定性。
- 所有对白重做，统一Breeze TTS 2。特朗普、佩洛西、Lawrence O’Donnell和Laura Ingraham全部用本人真实语音作参考；前两位复用原工程参考音，主播从官方节目取干净独白。加拿大总理改用Mark Carney真实录音锁定标准加拿大英语口音；其他虚构人物固定参考锁定声音和性别。逐句核对内容、角色、性别、重音、表演和时长，再进入视频。
- 全部口型视频使用MiniMax H3从新版首帧与新音轨重新生成；本轮Ming3音轨和SoulX视频不进入成片。接受H3较慢的生成速度，不自行回退。逐镜头可重试，state、参数和路径可追溯。
- 使用真实《纸牌屋》原声和已有新闻背景音乐，不自制替代曲。配乐阶段查找准确录音并记录来源与使用条件；两次否决采用相同重击音效，55秒硬切音乐，最后两秒静默。
- 地图使用Natural Earth真实国界，只标一个固定加拿大IDC坐标。双主播显示同一底图、同一坐标与图例，分别使用蓝白和蓝红包装。标题、身份条、字幕和虚构标识后期确定性排版，不复制真实台标。加拿大总理身份1秒内通过双语字幕明确。
- 全片明确FICTIONAL SATIRE与合成语音标识，不当作真实新闻或真实言论。用户委托作品与素材归user；开发测试和验收素材归development，不修改既有用户资源归类。

## 已定台词与表演
- 特朗普发布会：We build them here. Huge data centers, biggest in history.
- 佩洛西回应加拿大：It's outside of our country. 所有佩洛西台词坚定、自信、结论性，发音清楚、句尾落定，不犹豫、不疑问。
- 特朗普回应：Canada is our fifty-first state. 用户明确要求以is加强讽刺，属于戏仿改写；历史原话should be来源为https://www.govinfo.gov/content/pkg/DCPD-202500246/html/DCPD-202500246.htm。
- 顾问：What about... Canada? 前导词轻读，短停后重音落在Canada，沿用原版谨慎提出主意的感觉。
- 其他完整对白、中文译文、参考音和具体delivery见project.json。

## 实施提纲
1. 汇总最终剧本、表演要求、真实参考音与首帧，核验实际工具能力和来源，保存机器可读制作配置。
2. 统一完成Breeze对白修订，逐条检查并处理所有待修项；语音检查完成前不启动H3。
3. 用H3逐镜头驱动全部口播，检查脸部、身份、口型、动作和文字；失败只重做对应shot。极短句可用带前导静音的较长H3原片，再按帧裁切回原时段；对白仍使用原Breeze音轨。加拿大尾梗保持严肃、困惑、不笑的表情，首帧举杯以便明确放杯动作。
4. 完成真实配乐选取、确定性地图与包装、剪辑和混音；检查字幕同步、否决对称音效、55秒硬切与63秒静默。
5. 输出v2-preview.mp4、v2-final.mp4、v2-no-subs.mp4、SRT、timeline manifest、来源清单和QA。只有真实生产并验收的文件才标完成。
6. 网站提供可发现观看下载入口，实际播放、拖动、下载验收；相关测试通过、独立review后提交。

## 验收
全片63–68秒；新闻每人8秒；加拿大身份1秒可识别；无Greenland叙事；全部对白为Breeze并匹配最终台词、正确声音与表演；所有口型为新H3；重要人物脸部稳定；地图、坐标和标题准确；真实配乐来源可追溯；55秒后无BGM、63秒后静默；音频无削波；字幕同步；网站主流程可用；导出与资产齐备。

## 环境
远端fetch失败：GitHub HTTPS无法取得用户名，本轮按本地三源编号63。托管工作树/home/jing/.codex/worktrees/round63-bipartisan-v2/minimax，项目入口.worktrees/round63-bipartisan-v2，分支codex/round63-bipartisan-v2。原工作树中用户未提交的models/.gitignore及docs/design内容保留。会话改名脚本实际调用失败（app-server daemon version执行失败），未修改服务。
