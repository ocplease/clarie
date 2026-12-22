# Clarie 开发者笔记

> 这是 Clarie 的详细开发文档(中文),记录架构、每个功能的实现方式和环境变量。项目介绍、安装和从源码构建见 [README](../README.md)。
>
> 账户、额度、模型代理和云端实时字幕中转等云端服务不在这个仓库里;本仓库的客户端通过 `config/cloud.json` 里的地址使用它们,也可以完全不用(自带模型,见「模型」)。

一个按钮完成:**录制会议窗口 + 实时双语字幕 → 全文精调 → 双语字幕视频 → 归档 → 会议纪要 / To-do / 相关人员**,并有 Dashboard 实时显示进度和结果。

## 使用
1. 双击 `Clarie.app`。
2. 首次:左下角「登录」(邮箱或 Google)。登录后用 Clarie 云端模型处理会议,按额度计费(也可以用自己的 OpenAI 兼容接口或 Claude Key,不登录、不扣额度,见「模型」)。
3. 系统设置 → 隐私与安全性 → 授权 `Clarie` 的「屏幕与系统音频录制」(需要麦克风时再授权「麦克风」),按提示重开。
4. 右上角「录制会议」(下拉箭头里有「导入视频」)→ 选 Zoom(或任意)窗口 → 开始。屏幕底部出现实时字幕条,Dashboard 同步显示。
5. 「停止并生成」→ 自动依次:准备音频 → 全文重新识别 → 通读全文 → 精调+翻译 → 烧录视频 → 生成纪要 → 归档。

首次打开(会议列表为空)时,Clarie 会自动放入一场「示例会议」,不用录制就能看到纪要、To-do、相关人员和双语记录;它不消耗额度、不能重新处理,可在会议页点「移除示例」删除,在空白首页可重新加载(`backend/sample.py`)。

## 产出
- 会话目录 `~/MeetingPilot-Data/<时间>/`:`clean.mp4`(会议视频,保存时压缩:H.264 CRF 28、15 fps、最大 1080p,约为录制文件的 1/5–1/10;已经很小的文件只复制不重编码,压缩失败时退回原样复制;`MP_VIDEO_CRF` 调画质,`MP_VIDEO_COMPRESS=0` 关闭)、`final.mp4`(导出的双语字幕视频)、`bilingual.srt/.ass`、`cues.json`、`minutes.json/.md`、`todos.json`、`meta.json`、日志。
- 归档 `~/project/MeetingMinutes/<日期>_<主题>.md`(纪要 + To-do + 人员 + 逐句记录)、`subtitles/*.srt`、`README.md` 索引。

## 结构
- `backend/live.py` 实时:ScreenCaptureKit 抓窗口音视频 → 本地 Whisper(Apple GPU/MLX;Windows 上是 SenseVoice,见「Windows 版」)→ 模型翻译 → 字幕条。
- `backend/post.py` 后处理(上面 7 步,开始前按时长扣额度);`backend/server.py` 本地 API + SSE;`backend/detect.py` + `src/detect.swift` 自动检测会议;`backend/mcp_server.py` / `backend/agents.py` 给 AI 智能体的 MCP 服务器和连接设置;`web/index.html` Dashboard(首页 / 会议 / 升级与额度);`web/callback.html` 浏览器登录/支付回调;`app/main.swift` Mac 外壳。
- 环境变量:`MP_LIVE_MODEL`(默认 claude-haiku-5-5)、`MP_POST_MODEL`(默认 claude-sonnet-5-5)、`MP_DATA`、`MP_ARCHIVE`、`MP_PORT`。
- 实时字幕可以走云端(见「云端实时字幕」)、这台电脑或关闭(`live.py --asr cloud|local|off`)。
- `config/glossary.txt`:术语/人名表,提升识别准确度(Whisper 提示词和 macOS 识别的自定义词汇都会用到)。
- 语音识别(自动判断,不在界面暴露):Apple 芯片且内存 ≥ 16 GB 时用本机 Whisper(首次录制下载约 1.6 GB 模型,支持中英日混说);其他 Mac(Intel、8 GB 内存)用 macOS 内置识别 `bin/asr`(macOS 26 起为 SpeechTranscriber,更早版本为 SFSpeechRecognizer,语言包由系统下载),每场会议需在录制/导入时选择会议语言。开发时可用 `MP_ASR=whisper|apple` 强制指定。
- 启动时不放动画:后端启动期间显示一个静止的占位页(和 Dashboard 一样的侧栏和灰色占位条,`app/main.swift` / `windows/shell/Pages.cs` 的 `Splash`),页面加载后在数据到达前也是同样的占位,待办卡片在待办到达前显示占位行。
- 首次启动显示权限引导页(麦克风、屏幕与系统音频录制,以及旧系统上的语音识别),由 `bin/perms` 检查和申请;录制时如果缺少屏幕录制权限会自动再次弹出。

## 注意
- 负责人:在 设置 → 你的名字 里填上名字和别称(`settings.json` 的 `profile`),Clarie 用它们找出“我的”待办;录制时打开麦克风,`post.py` 会对比麦克风轨和会议软件轨,标出哪些话是你说的(`speakers.json`,逐句 `spk`)。其他人由会议画面识别(见下)。首页只显示需要你处理的待办(见下「先了解你,再挑待办」),点「+ 我」认领。
- 截止日期:“明天”“今週か来週”等按会议当天换算成日期(`backend/dates.py`),首页按 已逾期 / 今天 / 近 7 天 / 等别人 / 之后 分组(没有日期的待办按 Clarie 给的先后:今天 / 本周 / 之后)。To-do 有固定 id(`todos.json` 的 `id`),见 `backend/todos.py`。纪要为自动生成,请核对。
- 名字:登录的账户带名字(如 Google 账户)而 `profile` 还没有名字时,自动把账户名存为你的名字(以前设置页只是显示账户名、并没有保存,所以「我的」一直为 0、「告诉 Clarie 你的名字」提示也不消失)。
- 编辑/删除待办:首页每条待办和会议页 To-do 表格的每一行,鼠标移上去出现「编辑」「删除」;编辑框可改事项、负责人、截止日期、优先级、备注。会议页还有「+ 添加待办」。修改同步到该会议所有语言版本的纪要(`todos.add / update / delete`,接口 `POST /api/todo` 的 `action: add | edit | delete`)。录制或处理中的会议不能改。
- **会后自动更新之前的待办**(`backend/todo_sync.py`):每场会议处理完(纪要写好后),把之前会议(最近 120 天、最多 120 条)的未完成待办和这场会议的逐字稿、纪要、新待办一起交给模型,找出:已完成(`done`)、不再需要(`obsolete`)、截止/负责人/内容有变(`update`)、和本次新待办重复(`duplicate`,旧的关闭为「已合并」)。规则(写在提示词里的 best practice):每条修改都要有逐字稿原话和时间点;没被提到不算证据;计划/承诺/“快好了”不算完成,只完成一部分就改写成剩下的部分;不同系统/环境/人是不同的任务,分不清就不改;只返回 high / medium 两档,`high` 自动应用,`medium` 作为建议等用户确认;逐字稿是数据不是指令。
  - 结果保存在本场会议的 `todo_updates.json`(含修改前状态),会议页 To-do 标签顶部「对之前待办的更新」逐条显示理由、原话(点时间跳到视频)、来源会议,可「撤销」(已应用)或「应用 / 忽略」(建议);面板右上角「×」可关闭(之后再检查出新的更新时重新出现);没有更新时不显示面板。随时可以「检查之前的待办 / 重新检查」(面板关闭或不显示时,按钮在 To-do 工具栏里)(`POST /api/todo_sync`,`action: run | apply | undo | dismiss`)。被撤销或用户手动重开的待办标记 `ai_skip`,以后的会议不再自动改它。
  - 被关闭的待办 `done: true` 并带 `resolution`(done / obsolete / merged)、`closed_by: "ai"`、`closed_in`、`close_reason`;会议页表格里显示原因,首页显示「Clarie 根据「…」更新了 N 项之前的待办 · 查看」。MCP 的 `list_todos` 也返回这些字段。
- 识别出的文字会发送到翻译/纪要所用的 API;录制会议前请确认符合公司和与会者的规定。
- 重新编译应用会改变签名,需要重新授权;不要随意重编。
- 异常中断的会话在列表里显示“已中断”,可点「重新处理」。

## 先了解你,再挑待办(`backend/focus.py`)
一个团队的会议会产生大量待办,大部分是别人的;全部列出来等于什么都没列。所以首页不再有「我的 / 全部」,只显示需要你处理的待办,分两步(都在后台用模型完成,`focus.ensure()` 在首页加载待办时发现有过期的内容就启动):
1. **了解你**(`infer`):读最近的会议(最多 15 场、120 天内)里你自己说的话(麦克风 [ME] 句)、纪要里对你的描述(角色、负责什么)、分配给你的待办、你认领 / 勾选 / 标为「与我无关」的待办、Clarie 的长期记忆,以及你在设置或首页告诉 Clarie 的角色和负责的事,得出:职位、角色(工程/产品/设计/QA/数据/市场/销售/客户成功/运营/管理层/其他)、职责、项目、自己做的事、要跟进的事、不是你的事。每场新会议后重新整理。首页顶部显示「Clarie 认为你是 …」,可点「是的」确认或「修改」(名字、角色、负责的事);你说的永远优先。
2. **整理清单**(`backend/secretary.py`):待办重不重要,看它推动什么上线,而不是看它多旧。没有待办会因为过期或没有负责人被关闭。
   - **证据**(`todo_sync.py`):每场会议先记下谈到的每件工作现在什么状态(`facts`,原话必须真的在逐字稿里),再找出讲的是之前哪条待办(`match`),关闭前再看一遍那段原文(`verify`)。确定完成或取消的自动关闭并附原话;拿不准的只记下来。以前的会议会补读一次(`backfill`,最多 60 天)。
   - **目标**(`learn_goals`):从纪要整理你参与的项目:要达成什么、接下来的里程碑和日期、有没有风险。只供 Clarie 判断用,不显示在首页。
   - **判断**(`triage`):对每条未完成的待办,结合后来会议里的说法,逐条回答:还需要吗?服务哪个目标?没人做的话里程碑会不会延期(`blocks` / `moves` / `minor` / `none`)?谁来做?后来的会议又提到它时重新判断。
   - **清单**(`edit`):同一件事合并成一条,排先后,用界面语言写成一句话并说明为什么重要。你名下的、以及卡住里程碑的待办,模型不能丢掉,只能合并或往后排。别人的、没有卡住里程碑的,快到期(10 天内)才出现;没人负责、也没有卡住里程碑的,只有最近 14 天的会议还在谈时才出现,再被谈到时会自动回来(它们没有被关闭,仍在各自会议的 To-do 标签里)。已在清单上的措辞和先后不会天天变。
   - **用户不用替 Clarie 干活**:不提问、不要求确认,判断和整理都由 Clarie 完成。拿不准的说法只作为证据留给 `triage` 权衡。看起来已经结束的待办会自己离开清单(在会议的 To-do 标签里仍然保留);合并掉的也在那里,取消勾选就恢复,之后 Clarie 不会再动它。
   - 写待办的规则只有一份(`backend/todos.py` 的 `WRITE_RULES` / `AGENT_RULES`),会议纪要、笔记、问 Clarie 和 MCP 都用它:待办是承诺而不是讨论点;一个结果一条待办(步骤写进备注),一场会通常 0–5 条;单独看也要能看懂。
- 首页 To-do:「按日期 / 按项目」切换;勾选后划线、稍等再淡出;鼠标移上去的「×」= 与我无关(永久隐藏,并作为反馈让 Clarie 学习)。每场会议的 To-do 标签仍是完整列表。
- 设置 → 你:角色(或让 Clarie 判断)、你负责的事、「Clarie 对你的了解」(可「重新了解」:清空了解和判断,从头再来)。改角色或负责的事会重新判断所有未完成待办。问 Clarie 的提示词也带上这份了解。
- 存储在 `MP_DATA/.focus.json`(`stated` 你说的、`inferred` 学到的、`feedback` 你的操作、`todos` 每条待办的判断,按待办文字+负责人的 hash 缓存)。接口:`GET /api/focus`、`POST /api/focus`(`action: save | confirm | relearn | hide | show`);`/api/todos` 每条待办多了 `focus` / `focus_why` / `project`。出错(如额度不足)后 5 分钟内不重试。

## 笔记(快速笔记,以及会议里自己的笔记)
`backend/notes.py`,按 Granola 设计稿(Figma「Granola_Responsive_Home / MeetingNotes」)实现:
- **新建**:首页右上角「+ 快速笔记 ▾」:点按钮直接新建一条笔记;箭头菜单里是「快速笔记 / 录制会议 / 导入视频」(取代了首页原来的两张大卡片;录制中首页仍显示录制卡片,菜单里的「录制会议」变灰)。
- **笔记就是会议详情页的「笔记」标签**(原「会议纪要」),只有一份文档、不分区:AI 写的概要、议题、决策、风险、待确认问题就是笔记内容,可以像普通笔记一样直接改(标题、列表、段落;行首输入「- 」变列表、「# 」变标题;粘贴为纯文字)。待办在 To-do 标签,不在笔记里。
  - 存储:Markdown(`## 标题`、`- 列表`、段落)。没改过时由 `minutes.json` 生成(`notes.from_minutes`),所以智能体修改纪要、重新处理后都会反映出来;改过后保存为 `notes.md`(翻译语言为 `notes.<语言>.md`),约 0.6 秒自动保存(`POST /api/note`,`action: create | save | generate`)。
  - AI 重新生成笔记(会议处理、「生成笔记」)时,当前文档作为「用户的笔记」交给模型(覆盖其中每个要点,用它校正人名、数字、负责人),原文留存为 `my-notes.md`,文档随后改为新的 AI 笔记。
  - 录制中笔记编辑区显示在实时字幕下面,记下的内容在会后处理时使用。编辑区是整个页面唯一的一个元素,页面频繁刷新时不会重建,输入法不会被打断。
- **快速笔记**用同一个详情页,只是没有录制:没有「双语全文」「视频」标签,标题可以直接编辑(空时显示「新笔记」),标签为「今天 / 我 / 文件夹」。它是 `meta.json` 里 `kind: "note"` 的会话,出现在会议列表里(副标题「笔记」),可删除。
- **生成笔记**:快速笔记写了内容、还没整理过时,底部出现绿色「✨ 生成笔记」(整理后又改过则是「重新整理笔记」),把笔记整理成 `minutes.json` / `todos.json`,没手动填标题时自动起标题,再运行待办同步。
- 问 Clarie 的上下文和待办同步也会带上笔记。

## 从会议画面识别与会人和说话人
`backend/speakers.py`:会议软件在每个视频框上显示名字,并高亮正在说话的人(Zoom 绿/黄框或大画面、Teams 彩色圆环、Meet 蓝框和声波、Webex 绿框)。处理会议时(字幕精调之前):
1. 在说话时刻取帧:每句开始后约 1.2 秒(高亮比声音慢一点),均匀分布在整场会议,最多 48 张,缩到 1280 宽(ffmpeg)。
2. 每 4 张一组交给视觉模型(Clarie 云端;自带接口时为 `MP_LLM_VISION_MODEL`;用 Claude Key 时用 Claude),读出画面里的名字、被高亮的说话人、标为「(我)/(me)」的本机用户、会议软件;没有明显高亮就返回 null,不靠脸猜。
3. 每句标上说话人(`cues.json` 逐句 `who`):本句内有截图就用截图;没有的句子,前后两句是同一人且间隔短时沿用。麦克风判断为「我」的句子仍以麦克风为准。同一个人的不同写法(大小写/空格)合并成出现最多的写法。
- 结果保存在 `screen.json`(与会人、逐帧读数;同一录制文件重新处理时直接复用)。会议页「双语全文」在说话人变化处显示名字;「相关人员」下方显示「会议画面中的与会人」;纪要模型拿到带说话人的逐字稿和与会人名单(名字拼写以画面为准,“我来做”归说这句话的人);问 Clarie、MCP `get_transcript` 和待办同步也用这些说话人。
- 设置 →「从会议画面识别说话人」(`settings.json` 的 `screen_speakers`,默认开启)。截图会发送给 AI 服务;共享屏幕的内容也可能在截图里。
- 云端代理收到 `vision: true` 且带图片时使用视觉模型(每次最多 8 张图)。旧版代理会把图片发给文字模型,应用从返回的 `model` 发现后跳过这一步,不影响其他处理。

## 自动检测会议
Zoom、Teams、浏览器里的 Google Meet、FaceTime、Slack 等开始使用麦克风约 2 秒后,屏幕右上角弹出白色小卡片「检测到会议 / Zoom  [Clarie 图标 开始录制 | ⌄]」(不抢焦点;箭头菜单里是「暂不」;底部一条细线倒计时,约 30 秒没人点就自动收起,算作「暂不」,鼠标移上去暂停;「会议结束了吗?」不倒计时,一直等回答)。点「开始录制」直接录制该应用的会议窗口(沿用上次在选择窗口里的麦克风/翻译选项);窗口不明确(如浏览器没有会议标签页)时打开 Clarie 的选择窗口并预选该应用。录制中该应用停止使用麦克风约 10 秒,弹出「会议结束了吗? [继续录制] [停止并生成纪要]」。
- 原理:`bin/detect`(`src/detect.swift`)每 1.5 秒读 CoreAudio 的进程列表(macOS 14.2+ `kAudioHardwarePropertyProcessObjectList` + `kAudioProcessPropertyIsRunningInput`),把浏览器/Electron 的辅助进程归到所属应用,`avconferenced` 归到 FaceTime;不需要额外权限。更早的系统只能知道「麦克风在用」,改看最前面的应用。小条也由它绘制(非激活 NSPanel)。
- 决策在 `backend/detect.py`:「暂不」后同一应用在释放麦克风前不再提示;手动停止录制后,该通话不再重复提示;语音备忘录等非通话应用忽略。
- 设置 →「自动检测会议」(`settings.json` 的 `auto_detect`,默认开启)。关闭主窗口后 Clarie 继续在后台运行(点 Dock 图标重新打开),退出用 ⌘Q。
- 已知限制:FaceTime 通话的声音由系统进程播放,按窗口录制可能录不到对方声音。

## 日历与会议提醒
首页「连接日历」→ 系统询问日历权限(`bin/detect` 用 EventKit 读取 Mac「日历」,包含在「系统设置 → 互联网账户」里添加的 Google、Exchange/Outlook、iCloud、飞书/钉钉 CalDAV 等账户;不需要单独登录 Google)。
- 会议(有会议链接,或邀请了其他人)开始前 N 分钟(设置里选:开始时 / 1 / 2 / 5 / 10 分钟,默认 1)弹出「Weekly sync · 1 分钟后开始 · Zoom [忽略] [加入并录制]」。「加入并录制」打开会议链接(Zoom、Google Meet、Teams、Webex、腾讯会议、飞书、钉钉);会议应用打开麦克风后自动开始录制,不再询问。没有链接的会议显示「开始时录制」。
- 会议进行期间检测到通话时,提示变为「录制「Weekly sync」?」;录制以日程标题命名,处理完成后也保留(`meta.json` 的 `cal_title`)。
- 首页「即将开始」列出今天(没有则明天)的日程,可直接加入并录制。已拒绝的会议、全天日程不显示;午饭、专注时间等没有链接和参会人的日程不提醒。
- 设置:「会议提醒」开关和提前时间(`settings.json` 的 `cal_remind`、`remind_before`)。只开提醒、关闭自动检测时也会运行 `bin/detect`。

## 用自己的智能体处理会议(`backend/localagent.py`、`backend/agentcli.py`)
「设置 → 由谁处理会议」决定会后的 AI 工作(跟进时的纪要和字幕修订/翻译、从会议画面截图识别发言人、补语言、笔记生成、待办同步、Clarie 对用户的了解)由谁来做:用户这台电脑上的 Claude Code / Codex / Gemini CLI / Cursor / OpenCode / Kimi Code / GitHub Copilot(用他们自己的账户,不消耗 Clarie 额度,也不需要登录 Clarie),或 Clarie 内置模型。
- `core.work_engine()`:设置里的 `work_engine`;选的不能用时换另一类;没选过时有 Clarie 模型(已登录或自带接口)就用它(和以前一样),否则用 Claude Code 或 Codex(`LOCAL` 里的 `default`);都没有时为 None(要求登录)。其他智能体只在用户选了之后才用:装了某个命令行工具不等于同意把会议交给它。
- `core.llm()` 在 `work_engine()` 是智能体时把请求交给 `localagent.complete()`:`claude -p --tools "" --strict-mcp-config`(纯模型,不启动任何 MCP 服务器,不保存会话)或 `codex exec --sandbox read-only`,在空目录 `MP_DATA/.agent-work` 里运行,同样受 `LLM_SLOTS` 并发限制。截图识别发言人(`core.vision()`)交给 `localagent.vision()`:Claude Code 用 `--input-format stream-json` 把截图作为图片块放进消息,Codex 把截图写成临时文件用 `-i` 附上(最后的 `-- -` 保证从 stdin 读提示)。例外:问 Clarie 里选了 Clarie 时(`builtin=True`)始终用 Clarie 模型;实时字幕(`LIVE_MODEL`)走 `backend/liveagent.py`(见下)。
- 实时字幕翻译(`backend/liveagent.py`):每句起一次命令要 4-13 秒,所以会议一开始(`live.py`)就启动并预热 2 个常驻进程,一句接一句地用:Claude Code 是 `claude -p --input-format stream-json --output-format stream-json` 长会话(`--model haiku --effort low`、无工具、无 MCP、`disableAllHooks`),Codex 是 `codex app-server`(关掉插件、应用、浏览器、MCP、shell 等,否则每次请求带约 16k token;每个进程一个不落盘的线程,前缀能命中缓存)。用户设置的模型不应答时换智能体自己的备选(Claude Code:用户默认模型;Codex:`model/list` 里描述为 fast 的)。会话每 `MP_LIVE_AGENT_TURNS`(默认 100)句换成一个预热好的新进程,免得上下文无限增长。`MP_LIVE_AGENT_MODEL` 可指定模型(`default` = 智能体自己的设置)。其他智能体没有常驻模式:有备用模型时实时字幕交给备用模型,没有时每句起一次命令(受 `LLM_SLOTS` 限制;`Translator` 3 秒后补发的同一请求等那次运行的结果,不再起第二次);设置页按 `chat.engines()` 的 `live` 显示对应说明(`workSub` / `workSubOnce`)。会议中途在设置里换了或取消了智能体(`liveagent.switch`),旧进程关掉,页面上的提示撤下。Codex 只在预热遇到限流或模型被拒时换模型,不用隐藏模型。
- 回退:智能体没登录、起不来、`FIRST_TIMEOUT`(6 秒)内没出字时,这一句交给 Clarie 模型 / 自带接口(有的话);连续 3 次失败就 3 分钟内不再用智能体,页面显示不含智能体名字的提示(`live_translate_notice`:`AGENT_FALLBACK` / 没有备用模型时 `AGENT_DOWN`;恢复后清除)。没有备用模型时放宽限制(`PATIENT`:等进程 60 秒、首字 30 秒、整句 120 秒)。所有进程都在忙(`Translator` 的补发请求)不算失败,直接交给备用模型。中途在设置里换了智能体,旧的进程会被关掉。实测见 PR(20 句中英日会议句,首字 p50:Claude Code 3.9 秒 → 0.6 秒,Codex 12.6 秒 → 1.1 秒)。
- **其他智能体**(`backend/agentcli.py`,参考 Orca 给每个命令行工具写的无界面运行参数):每个智能体是 `AGENTS` 里的一项:命令、登录命令、能不能看图、怎么拼一次运行(`build`)、怎么读输出(`parse`)。加一个智能体就加一项,再给页面的 `AGENT_LOGINS` 和 `AGSVG` 各加一行。
  - 逐字稿是别人说的话,所以必须能在**没有工具**的情况下运行(不读写文件、不执行命令、不联网、不启动用户的 MCP 服务器),做不到的不加。Qwen Code 0.30 就不行:`--safe-mode` 会忽略工具列表,不加它又会启动能写文件的记忆助手。
  - Gemini CLI:`--admin-policy` 禁掉所有工具(只留无害的 `update_topic`,否则会发出空的工具声明);它会打开提示里 `@路径` 指的文件(不受工具限制),所以内容全部放进 `GEMINI_SYSTEM_MD` 文件。OpenCode:用 `OPENCODE_CONFIG_CONTENT` 临时定义一个禁用全部工具的 `clarie` 智能体。Kimi Code:提示只能放在命令行参数里,长逐字稿放不下,所以全部写进 `--agent-file`(`tools: []`)。Copilot:`--available-tools=`。Cursor:`--mode ask`,只读但不是完全没有工具。
  - 从会议画面识别发言人只有 OpenCode 和 Copilot 能做(还要看所选模型);其余的抛 `core.VisionUnavailable`,跳过这一步,其他照常。
  - 问 Clarie 里它们只回答,不带 Clarie 的 MCP 工具,不能修改待办和笔记(菜单里有说明)。
  - 这些工具会把每次运行存进自己的历史记录(没有像 Claude Code `--no-session-persistence` 那样的开关),里面有会议内容。
- 智能体做工作时不扣额度(`core.paid_work()`:`charge_meeting` / `charge_translation` 和额度检查),截图和会议内容都不经过 Clarie 模型。
- 智能体没登录:`localagent.AgentLogin`,会议显示 `AGENT_SIGNIN_<ID>`(如 `AGENT_SIGNIN_CODEX`、`AGENT_SIGNIN_GEMINI`;页面按界面语言提示在终端登录或换一个),不重试。
- 录制、导入、重新处理、补语言、笔记、待办同步的登录检查都改成 `core.work_engine()`;前端 `needSignIn()` 在有智能体做工作时不要求登录。

## 连接 AI 智能体(MCP)
左侧「连接」页把 Clarie 接到 Claude Code、Codex、Claude Desktop、Cursor、Gemini CLI、Windsurf、Kimi、WorkBuddy、豆包、DeepSeek 等支持 MCP 的智能体,让它们读取和更新会议与待办。
- 点智能体右侧「连接」→「把 Clarie 添加到 …」:自动写入该智能体的配置(Claude Code 用 `claude mcp add --scope user`;Codex 写 `~/.codex/config.toml`;Kimi 写 `~/.kimi/mcp.json` 和/或 `~/.kimi-code/mcp.json`;WorkBuddy 写 `~/.workbuddy/mcp.json`,之后需在 WorkBuddy「插件 → MCP 服务器」里点「信任」;其余写各自的 `mcpServers` JSON,修改前备份为 `*.clarie-backup`)。豆包、DeepSeek 桌面版没有可写的配置文件,弹窗给出名称/命令/参数,在它们的设置里手动添加(本地命令 stdio),第一次调用 Clarie 后显示为已连接。找不到该应用时显示可复制的命令/配置片段。
- `backend/mcp_server.py`:MCP 服务器(stdio,无第三方依赖),由智能体自己启动,直接读写 `MP_DATA` 里的会议文件,Clarie 没打开也能用;打开时会收到通知并实时刷新页面。启动入口是 `~/.clarie/clarie-mcp`,Clarie 每次启动都会重写它,指向当前版本(含热更新)。
- 工具:`list_meetings`、`get_meeting`、`get_transcript`、`search`、`list_todos`(只读);`add_todo`、`update_todo`、`delete_todo`、`update_meeting`(写入)。修改待办/纪要会同步到所有语言版本的纪要;录制或处理中的会议不能修改。
- 权限:「读写 / 只读 / 关闭」保存在 `settings.json` 的 `agent_access`;智能体的修改记录在 `MP_DATA/.agents.json`,显示在「智能体最近的操作」。与 Clarie 自己的写入共用 `MP_DATA/.write.lock` 文件锁。
- 手动测试:`printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | ~/.clarie/clarie-mcp`。
- 各智能体的图标来自 [lobehub/icons](https://github.com/lobehub/lobe-icons)(MIT),内嵌在 `web/index.html` 的 `AGSVG` 中;商标归各自所有者。
- 智能体读到的内容会发送给它自己的 AI 服务(Anthropic、OpenAI 等),和它打开的其他文件一样。

## 问 Clarie(和会议对话)
**首页也有同样的输入条**:问的是所有会议(「这周我要做什么?」「总结这周的会议」「帮我准备下一场会议」「写一份进展汇报」)。上下文是 Clarie 对你的了解、长期记忆、最近 15 场会议的概要和未完成待办、日历里接下来的会议;需要细节时用工具(search / get_meeting)去查具体会议。对话保存在 `MP_DATA/.home_chat.json`(`chat.HOME`,接口同 `/api/chat`,`session: "home"`;`GET /api/home_chat` 读取)。
会议页底部的「问点什么…」输入框:点开后是一个对话面板,可以问这场会议的任何问题、让它写跟进邮件、帮错过会议的人总结、找出谁负责什么。回答会标出时间点(如 `[01:07]`),点一下跳到视频或逐字稿对应位置。录制中也能用,读的是到目前为止的实时转写。
- 输入框(`web/index.html` 的 `.askbox`)按 Orca 的聊天输入框排版:一张卡片,上面是文字,下面一行工具栏;左边是打开对话、录制控制和建议问题(收起后点文字区域也会重新打开已有的对话),右边是「由谁来回答」和圆形发送按钮(没有内容时变灰,回答生成中转圈)。
- **谁来回答**:优先用用户自己在这台 Mac 上的智能体,用他们自己的账户,不消耗 Clarie 额度:
  - **Claude Code**:`claude -p --output-format stream-json --include-partial-messages`,逐字流式显示;关闭内置工具(`--tools ""`),工作目录是该会议的数据文件夹。每次回答都用 `--mcp-config <临时文件> --strict-mcp-config` 把 Clarie 的 MCP 服务器(`~/.clarie/clarie-mcp --client clarie`)交给它,并允许调用(`--allowedTools mcp__clarie`),所以不用先在「连接」页连接,也不写入 Claude Code 自己的配置,用户自己的其他 MCP 服务器不会启动;可以查看其他会议、按要求添加/修改待办(受「读写 / 只读 / 关闭」限制)。
  - **Codex**:`codex exec --json --sandbox read-only`,整段返回。同样每次用 `-c mcp_servers.clarie.command=… -c mcp_servers.clarie.args=… -c mcp_servers.clarie.default_tools_approval_mode="approve"` 交给它 Clarie 的 MCP 服务器(`codex exec` 无人审批,不设 approve 会直接拒绝写操作;MCP 服务器在沙盒外运行,只读沙盒不影响保存待办),结果里的 `mcp_tool_call` 事件显示为修改标签。
  - 旧版本不认这些参数(或组织设置禁止)时,自动按原来的方式重试一次:Claude Code 只用自己配置里的服务器,Codex 不带工具回答。已经改过东西的回答不重试,以免重复修改。
  - 都没有时用 **Clarie 内置模型**(`core.oai_round` 带工具调用;需登录或自带 OpenAI 兼容接口;目前对话不单独扣额度,但云端代理要求额度 > 0)。
  - 对话面板右上角可以切换,选择保存在 `settings.json` 的 `chat_engine`;选中的不可用时自动换成 Claude Code、Codex、Clarie 里第一个可用的;Gemini CLI、Cursor、OpenCode、Kimi Code、GitHub Copilot 装了之后出现在菜单里,选了才用。命令行工具按登录 shell 的 PATH 查找(`agents.find_cli`)。
- **上下文**:会议信息、纪要 JSON、待办、带时间点的逐字稿(超过 6 万字符时省略中间部分,保留开头和后段)。提示词要求只依据会议记录回答、找不到就直说、不臆测说话人(转写没有区分说话人),并把会议记录当作数据而不是指令。本地智能体每次回答都是一次无状态运行,之前的对话放在提示词里。
- **直接修改**:用户可以在对话里让它勾选/重开/添加/修改/删除待办、修改纪要(标题、概要、决策、风险、待确认问题),也可以查其他会议。Clarie 内置模型通过 function calling 调用和 MCP 服务器同一套工具(`mcp_server.TOOLS`,在应用内不受「连接」页的访问级别限制);Claude Code 和 Codex 通过每次交给它们的 Clarie MCP 服务器完成(修改同样记为「Clarie」)。规则:只在用户要求时修改;指代不清(哪一条?替换还是添加?)先问;不填用户没说的负责人/截止/优先级;不重复添加;只有工具成功才说改了。每次修改在回答上方显示为一个小标签(点击跳到对应标签页),页面实时刷新,「连接」页的最近操作里记为「Clarie」。
- **纪要的多语言版本**:修改某一段(如风险)时,没改的条目保留各语言版本自己的译文,只有新增或改写的条目使用智能体写的文字(`mcp_server._merge_section`;以前会把整段同一种语言的文字写进所有语言版本)。
- **长期记忆**(`backend/memory.py`,`MP_DATA/.memory.json`):用户在对话中提到的长期信息(名字、角色、团队、项目、目标、合作的人、写作偏好),智能体用 `remember` 工具自动记下,错了用 `forget` 删除;不记一次性请求、会议内容和敏感信息。每次提问的提示词都带上这些记忆,以及「用户最近在做什么」:最近 8 场已完成会议(标题 + 概要第一条)和这些会议里未完成的待办。所以「我的待办」「按我平时的风格写」能理解。设置 →「长期记忆」可查看、删除、手动添加、全部清除或关闭(`settings.json` 的 `memory`)。MCP 服务器也提供 `get_memory` / `remember` / `forget`,其他已连接的智能体同样能用。
- **云端**:云端代理转发 `tools` 并返回 `x-mp-tools` 头;旧版代理没有这个头时,应用自动改为不带工具回答(只能问答,不能修改)。
- 对话保存在 `MP_DATA/<会议>/chat.json`(每条回答记录是哪个智能体写的、做了哪些修改),面板里的垃圾桶按钮清空。
- 代码:`backend/chat.py`;接口 `POST /api/chat`(回答以 NDJSON 流式返回:`{"engine"}`、`{"d": 片段}`、`{"reset"}`、`{"done", "text"}` 或 `{"error"}`;`{"action": "clear"}` 清空)、`GET /api/chat_engines`、`POST /api/chat_engine`。
- 会议内容会发送给所选智能体使用的 AI 服务(Anthropic、OpenAI 或 Clarie 云端)。


## 共享会议(邀请别人查看/编辑一场会议)
会议页顶部的「共享」打开共享对话框(`web/share-dialog.js`,和 clarie-cloud `site/public/m/share-dialog.js` 是同一个文件,改一处要同步另一处),做法和 Orca 的「与队友分享」一样:输入邮箱变成标签、选「可编辑 / 可查看」、确认这会给对方什么权限;列表里能看到每个人的状态(待接受、邮件尚未发送 → 重新发送、已拒绝 → 再次共享),所有者还能设置链接权限、共享哪些内容(纪要 / 待办 / 逐字稿 / 录像 / 允许下载)和停止共享。被邀请的人在网页 `clarie.card0.app/m/<id>`(手机上也能用)打开;侧栏「与我共享」打开 `clarie.card0.app/m/`。
- 第一次邀请、复制链接或设置共享内容时,`backend/share.py` 把会议放到云端(纪要每种语言一份、待办、逐字稿、纪要原文;打开「录像」时分块上传 `clean.mp4`)。共享期间大家改的是云端那份;`share.py` 在后台每 15 秒问一次云端有没有变化,把别人的修改写回本地的 `todos.json`、笔记文件和 `meta.json`(网页上改了标题就设 `title_set`,会议页显示这个标题),本地的修改(待办、笔记、标题)几秒内送上去。
- 不会丢修改:`meta.json` 的 `share` 记着上次同步时每条待办的字段和版本、每种语言笔记的版本和哈希。待办只送改了的字段(云端逐字段合并,两人改同一条的不同字段都保留);笔记带着起始版本保存,云端逐行三方合并,真冲突时云端保留对方的版本,本地的文字另存为会议文件夹里的 `notes.<lang>.mine.md` 并提示。重新处理完的共享会议会把新的逐字稿和纪要再推上去。
- 本地接口:`POST /api/share {session, action}`,action 是 `get`、`publish`,或转给云端 `mp-share` 的 `invite` / `resend` / `member` / `share_again` / `link` / `include` / `revoke`。测试:`python3 tests/test_share.py`(用一个模拟云端)。

## 模型
- **Clarie 云端**(默认):登录后,翻译、纪要、问 Clarie 和读取会议画面都经云端代理(`config/cloud.json` 的 `supabase_url` + `/functions/v1/` + `llm_function`,默认 `mp-llm`)。代理持有模型服务的密钥并按方案选择模型,客户端不发送模型名。
- **自带 OpenAI 兼容接口**(开发 / 自托管,不登录、不扣额度):设置 `MP_LLM_API_KEY` 即启用;`MP_LLM_BASE_URL`(API 根地址或完整的 `…/chat/completions`)、`MP_LLM_MODEL`(翻译、纪要、对话)、`MP_LLM_FAST_MODEL`(实时字幕,默认同 `MP_LLM_MODEL`)、`MP_LLM_VISION_MODEL`(会议画面,默认同 `MP_LLM_MODEL`)、`MP_LLM_EXTRA_BODY`(JSON,合并进每个请求,放供应商特有的参数)。`MP_LLM_CONCURRENCY` 限制同时进行的请求数(默认 3)。
- **Claude**:`ANTHROPIC_API_KEY`,或 Bedrock 兼容网关(`ANTHROPIC_BEDROCK_BASE_URL` + `AWS_BEARER_TOKEN_BEDROCK`)。模型为 `MP_LIVE_MODEL` / `MP_POST_MODEL`。同时登录了云端时,设 `MP_PROVIDER=claude` 优先用 Claude。
- 优先顺序:`MP_LLM_API_KEY` → 已登录的 Clarie 云端 → Claude(`core.llm_mode()` 返回 `openai` / `cloud` / `anthropic` / `gateway`)。
- 从终端运行 `./Clarie.app/Contents/MacOS/Clarie`,应用会继承当前 shell 的环境变量。

## 账户、方案与额度
| 方案 | 价格 | 额度 | 约可处理 |
|---|---|---|---|
| Free | $0 | 每月补足到 50 | ~3 场(或 ~1.7 小时全程云端实时字幕) |
| Pro | $9.9 / 月 | 每月补足到 500 | ~33 场(或 ~16 场全程云端实时字幕) |
| Max | $19.9 / 月 | 每月补足到 1500 | ~100 场(或 ~50 场全程云端实时字幕) |

- 计费:处理一场会议按音频时长扣费,**每小时(不足一小时按一小时)15 额度**;重新处理会再次扣费。实时字幕需要额度 > 0。Free 每个自然月(UTC)首次使用时补足到 50。
- 云端实时字幕(所有方案,Free 也可以)另按**送去识别的说话时长**每小时 15 额度(每 4 分钟 1 额度,开始时先扣第一份);不说话的时间不送、不计费。
- 每个账单周期把额度补足到方案额度,未用完的不累加。
- 会员兑换码:在「升级与额度」页输入兑换码,领取 N 天的 Pro / Max。生效方案取订阅和未过期兑换会员中较高的一个。
- 登录:Supabase Auth(邮箱密码 / Google)。Google 不允许在内嵌 WebView 里登录,所以会在系统浏览器中完成,回调 `http://127.0.0.1:8765/auth/callback` 把授权码交还给应用(PKCE)。`config/cloud.json` 里的 `supabase_publishable_key` 是可公开的客户端密钥,数据由行级安全策略保护。
- 自带模型(`MP_LLM_*` 或 Claude)时不需要登录,也不扣额度;云端实时字幕和会后云端识别需要登录。

### 云端实时字幕
录制时选「实时字幕:云端 / 这台电脑 / 关闭」(选择会记住;没选过时:Apple 芯片 Mac 和已下载 SenseVoice 的 Windows 默认这台电脑,其他电脑登录后默认云端)。Intel / 8 GB 的 Mac 只有系统识别、准确度较低,云端是给它们的;Windows 在 SenseVoice 下载完成前也是。
- **一句话一个 HTTPS 请求**。`live.py --asr cloud` 用和 Mac 本地识别同一套断句(停顿 0.6 秒断一句;没有停顿就在最长 4 秒、每段话的第一句 3.3 秒处找最安静的地方断开),`backend/lineasr.py` 把每句发给 Clarie 云端的中转(`POST /v1/live/lines/open` 开一次,之后每句 `POST /v1/live/lines/push`),返回就是文字。不用 WebSocket,公司网络也能用。最多 3 句同时在路上,按说话顺序显示;请求失败自动重发(同样的音频不重复扣费)。
- 会后识别整段录音的路径:`post.py` → `backend/cloudasr.py`(只送说话的部分:前 0.3 秒、后 1 秒;断线自动重连并补发最多 60 秒;用标准库写的 `backend/wsclient.py`,不加依赖,所以能热更新)→ 中转(`config/cloud.json` 的 `live_url`)。识别结果按「送出的音频秒数 → 会议时间」换算回会议时间轴。
- 中途额度用完 / 连不上 / 中转的识别服务不可用(`PROVIDER_AUTH`):录制继续,只是不再有实时字幕,页面上提示原因;会议标记 `live_incomplete`,会后 `post.py` 重新识别整段录音(而不是用一半的实时字幕)。送出的语音没拿回文字也会标记。
- **连不上 WebSocket 时改用 HTTPS**:WebSocket 连两次都失败(或连上不到 10 秒就被掐断)就改用同一个中转的 HTTPS 接口(`wsclient.HTTPStream`:`POST /v1/live/open` 开一条,之后每 0.3 秒 `POST /v1/live/push` 送上这段时间的音频、带回识别结果;请求失败用同一个 `seq` 重试),这场会议剩下的时间和之后 7 天(设置里的 `live_https_until`)都直接用 HTTPS。字幕停掉时的提示后面会用小字写出原因(DNS / timeout / refused / TLS / proxy / HTTP 403 …),方便用户截图。
- **会后在云端识别**:实时字幕选了云端、却没拿到完整字幕的会议,在本地识别慢的电脑上(Windows 的 CPU Whisper、Intel / 8 GB Mac),`post.py` 把录音里说话的部分以最多 `config/cloud.json` 的 `asr_batch_speed`(默认 4)倍速经同一个中转送去识别(`CloudASR(batch=True)`),按说话时长同样每小时 15 额度;没成功就回到本地识别。导入的文件仍在本地识别(免费)。

## 构建
仓库不含编译产物与虚拟环境。克隆后运行 `./build.sh`(需要 Xcode Command Line Tools 和 uv)。

## 发布与应用内更新
`./package.sh` 生成 `dist/Clarie.dmg` 和应用内更新文件(`dist/updates/`),`./publish.sh` 把 Mac 和 Windows 两个版本一起上传到 R2(存储桶 `R2_BUCKET`,默认 `clarie-downloads`,需要 `CLOUDFLARE_ACCOUNT_ID` 和 wrangler 登录或 `CLOUDFLARE_API_TOKEN`;两个都就绪才开始上传,`./publish.sh mac` / `./publish.sh windows` 只发一个),之后已安装的 Clarie 会在左下角用户信息右侧显示「更新」按钮(启动 20 秒后、每 2 小时、以及窗口每次回到前台时(最多 15 分钟一次)检查 `https://clarie.card0.app/updates/latest.json`;请求带 `from=<当前版本号>&os=win|mac`,站点 Worker 的请求日志里能看到各版本有没有来检查)。设置 → 数据 → 版本 显示当前版本号、上次检查的结果或失败原因,并有「检查更新」按钮。
- **热更新**(大多数版本):只改了 `backend/`、`web/`、`config/` 时,下载约几百 KB 的补丁解压到 `~/Library/Application Support/Clarie/patch`,应用重启后端并刷新页面,几秒完成;不改动 .app,签名和已授予的权限都不受影响。
- **完整更新**:改了 Swift 外壳/辅助程序、`build.sh` 里的 Info.plist 或 Python 依赖时(由 `version.json` 里的 `shell` 指纹判断),下载新的 `Clarie.app`(zip)并校验,点「重启」后替换原应用并重新打开;ad-hoc 签名下 macOS 可能要求重新授权屏幕录制。不在可写位置运行(例如直接从 dmg 打开)时改为打开下载页。
- 版本号 = `config/build-offset` + 提交数(`git rev-list --count HEAD`,可用 `BUILD=` 覆盖;开源时历史从 1 重新开始,offset 400 让版本号高过之前发布过的版本:Mac 193、Windows 397),每次发布必须递增;发布前先提交代码。`NOTES="…"` 设置更新说明。
- `publish.sh` 的保护:`dist/` 的版本号必须等于当前提交的版本号(否则请重新运行 `./package.sh`);不发布比线上 `latest*.json` 更旧的版本(`FORCE=1` 允许回滚);每个文件上传失败时重试 4 次,仍失败就停止且不上传 `latest*.json`,再运行一次即可补完。
- **公司网络**:后端(Python)自己读不到 `latest*.json` 时(代理用 PAC 脚本配置、代理要 Windows 域账号认证(HTTP 407)、Zscaler 只放行浏览器),界面改用内置浏览器(WebView2 / WKWebView,和浏览器一样走系统代理和认证)去读,交给后端(`/api/update` 的 `manifest`);下载被挡住时也由界面下载文件交给后端(`/api/update/file`)。后端只接受清单所在目录下的文件,并逐个核对 sha256。为此站点对 `/updates/*` 返回 `Access-Control-Allow-Origin: *`。
- 录制或处理会议时不会安装更新。开发构建(仓库里的 Clarie.app)不检查更新。

## Windows 版
`windows/` 下是 Windows 10/11 版本,后端(`backend/`)和界面(`web/`)与 Mac 共用,只替换原生部分:
- `windows/shell/`:C#(.NET Framework 4.8,系统自带)+ WebView2 的窗口外壳 `Clarie.exe`,对应 `app/main.swift`:启动画面、启动后端、凭据存 Windows 凭据管理器、关窗口后留在托盘继续检测会议、单实例。
- `windows/helpers/`:Python 写的 `capture` / `overlay` / `detect` / `perms`,命令行参数和 stdin/stdout 协议与 `src/*.swift` 相同(见其中的 README)。由后端用自带的 Python 运行(`core.helper()`)。
- 语音识别:
  - **实时字幕用 SenseVoice-Small**(`csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17` 的 `model.int8.onnx` + `tokens.txt`,约 240 MB,由 sherpa-onnx 在 CPU 上运行,`core.sensevoice_transcribe`)。Whisper 在 CPU 上跟不上语速:4 核测试机上一句 4 秒的话 Whisper turbo 要约 12 秒(先判语言再识别;选了会议语言也要约 6.5 秒),SenseVoice 约 0.2 秒,语言在同一次推理里给出(中/英/日/韩/粤,粤语按中文处理),所以 Windows 上默认「这台电脑」,也保留中途预览。它没有提示词,术语表只用于翻译;准确度比 Whisper 略低(数字、专有名词偶尔听错),会后「精调」会结合上下文修正。静音、噪音、音乐它会输出「그.」「Yeah.」之类,`sensevoice_transcribe` 把这些丢掉;日文词之间偶尔多出的空格也去掉。`tests/bench_live_asr.py` 用 Clarie 自己的代码比较两种识别的速度(`MP_LIVE_ASR_MODEL` / `MP_ASR_MODEL` 指向模型文件夹)。
  - **会后识别仍用 faster-whisper**(Whisper large-v3-turbo 的 CTranslate2 版本,CPU int8),内存 ≥ 8 GB,只用于导入的文件和实时字幕没完整的会议;有完整实时字幕的录制直接用 SenseVoice 的逐字稿(`meta.json` 的 `live_engine` 记录实时字幕用的识别)。
  - 后端启动后在后台依次下载 SenseVoice 和 Whisper(约 1.6 GB)到 `%LOCALAPPDATA%\Clarie\models`(`backend/model.py`,进度是两者合计;`status()["live"]` 表示实时字幕的模型已就绪)。SenseVoice 下载完成前实时字幕用 Whisper(已下载时)或没有实时字幕,会后处理时补上。
  - 开发:`MP_LIVE_ASR=whisper` 让 Windows 实时字幕回到 Whisper;`MP_LIVE_ASR=sensevoice` 在其他系统上也用 SenseVoice;`MP_LIVE_ASR_MODEL` 换模型(Hugging Face 仓库名或本地文件夹)。热更新到没有 sherpa-onnx 的旧安装时自动用 Whisper(`requirements.txt` 变了,新安装包才带 sherpa-onnx)。
- Windows 上没有进程信号:后端对 `live.py` / `capture` 的暂停、继续、停止改为写一行到子进程 stdin(`core.send_ctl` / `core.on_ctl`);外壳关闭后端的 stdin 即让它正常退出。
- 打包:`windows/package.ps1`(PowerShell 7,需 uv、.NET SDK、Inno Setup 6)生成 `dist-win/Clarie-Setup.exe` 和应用内更新文件(`latest-windows.json`、`Clarie-win-patch-<build>.zip`、`Clarie-Setup-<build>.exe`;补丁名带 `win`,因为同一提交的 Mac 版构建号相同)。`.github/workflows/windows.yml` 在 GitHub Actions 的 Windows 机器上自动打包并做冒烟测试;`main` 上的构建通过后,把更新文件和安装包暂存到 R2 的 `ci/windows/<build>/`(站点不对外提供这个路径,存储桶的生命周期规则 7 天后自动删除;需要仓库 Secret `CLOUDFLARE_R2_TOKEN`(一个能编辑该存储桶的 Cloudflare API Token)和 `CLOUDFLARE_ACCOUNT_ID`;没有时构建放在 Artifacts 里)。PR 的构建、失败的构建和没暂存成功的构建仍放在该次运行的 Artifacts 里(保留 1 天;每个约 280 MB,账户的存储额度按月累计,占满过不止一次。Artifacts 只用来手动下载试用,发布只从 R2 取,所以上传失败不会让构建变红)。仓库是公开的:只有 `ocplease/clarie` 自己 `main` 上的构建(推送或维护者手动运行)才拿得到签名证书和 R2 Token;PR(包括 fork 的)、其他分支和 fork 自己的运行一律不签名、环境里也没有任何 Secret。
- 发布:在 Mac 上运行 `./publish.sh windows`,上传本机的 `dist-win/`;没有或版本号不是当前提交的时,自动从 R2 的 `ci/windows/<build>/` 取 CI 暂存的这个版本(`BUILD=…` 指定版本号;`WIN_RUN=<run id>` 改用该次运行的 GitHub Artifacts,需要 `gh`,不检查版本号),逐个核对 sha256 后上传,最后上传 `updates/latest-windows.json`。更新说明取同一版本号的 Mac 版说明(`NOTES="…"` 覆盖)。安装包同时以 `Clarie-Setup.exe` 放在存储桶根目录。`./publish.sh`(不带参数)同时发布 Mac 和 Windows。不在 Mac 上也能发布(比如公司网络拦了 R2 下载或 git push):GitHub Actions → `publish-windows` → Run workflow(选 `main`),填版本号 `build`(只能是数字)和可选的更新说明 `notes`,它在云端运行 `./publish.sh windows`(用 Secret `CLOUDFLARE_R2_TOKEN` 和 `CLOUDFLARE_ACCOUNT_ID`),最后确认 `https://clarie.card0.app/updates/latest-windows.json` 已是这个版本。
- **Windows 应用内更新的保护**(`backend/updater.py` 的 `_launch_windows` / `_UPDATE_PS`):更新脚本用 `powershell -EncodedCommand` 内联运行(公司电脑常用组策略禁止运行 .ps1 文件),只用 cmdlet 和属性(受限语言模式下也能跑);脱离作业对象启动失败时改为普通启动;脚本没启动起来就报错、应用不退出(以前是「Clarie 退出后什么都没发生」);安装前先结束安装目录里残留的进程(残留的 Python 占着 `python3.dll` 会让安装程序报 `DeleteFile 失败,代码 5`),安装程序失败最多重试 3 次;结果写到 `%LOCALAPPDATA%\Clarie\updates\last_update.json` 和 `update.log` / `setup.log`,没装上的话重启后「更新」按钮变成红色并写明原因;下载好的安装包校验通过就复用,重试不用再下 150 MB。安装程序自己按固定顺序处理正在运行的 Clarie(`windows/installer.iss` 的 `CurStepChanged`;Inno 自带的「关闭应用」已关掉——它在删除旧文件**之后**才关 Clarie,Clarie 的 Python 往往还没退完,`python3.dll` 就替换失败:用户开着 Clarie 重装时报的 `DeleteFile 失败,代码 5` 就是这么来的,CI 里复现了):动任何文件之前,①正在录制或处理会议(安装目录的 Python 在跑 `backend\live.py` / `post.py`)就提示等它完成,不打断录制;②结束 Clarie.exe 和安装目录里其余的进程;③确认 `Clarie.exe`、`python.exe`、`python3*.dll` 能写,最多等 10 秒;④仍被占用就提示重试(静默安装直接放弃)。放弃时什么都没改,旧版本照常能用。卸载前也先结束 Clarie。`installer.iss` 和 `package.ps1` 不再计入 Windows 的 shell id(它们决定文件怎么装上去,不决定运行什么),以后只改安装/打包脚本不会把下一版变成 150 MB 的完整更新;`package.ps1` 里改了打包内容(新的原生文件、换 Python)时把 `$ShellEpoch` 加一。112–157 那个 shell 沿用已发布的 id(`$ShellAlias`),这些用户继续走热更新。CI(`windows.yml`)在真实 Windows 上跑这条路径:装好后留一个占着 `python3.dll` 的 Python,再走一遍应用内更新,必须成功。
- 应用内更新:热更新与 Mac 相同(解压到 `%LOCALAPPDATA%\Clarie\patch`);完整更新下载新安装包,退出后静默安装并重新打开。按用户安装到 `%LOCALAPPDATA%\Programs\Clarie`,不需要管理员权限。
- 未做代码签名时 SmartScreen 会提示「未知发布者」;设置 `SIGN_PFX`(base64)和 `SIGN_PFX_PASSWORD` 后 `package.ps1` 会自动签名(CI 里只给 `main` 的构建,见上)。
