<h1 align="center">
  <a href="https://clarie.card0.app/zh/"><img src="../assets/logo.png" alt="Clarie" width="64" valign="middle" /></a> Clarie
</h1>

<p align="center">
  <a href="https://github.com/ocplease/clarie"><img src="https://img.shields.io/github/stars/ocplease/clarie?style=flat&amp;label=%E2%98%85&amp;color=4f6b10" alt="GitHub stars" /></a>
  <img src="https://img.shields.io/badge/license-MIT-4f6b10?style=flat" alt="License: MIT" />
  <img src="https://img.shields.io/badge/macOS%20%7C%20Windows-4493F8?style=flat-square" alt="支持 macOS 和 Windows" />
</p>

<p align="center">
  <sub><a href="../../README.md">English</a> · <a href="README.ja.md">日本語</a></sub>
</p>

<h2 align="center">任何会议软件,实时双语字幕。<br/>会议结束,自动生成纪要和待办。不用机器人进会。</h2>

<p align="center">
  Clarie 是一款免费开源的 <b>macOS / Windows</b> 桌面应用。Zoom、Teams、Meet、飞书、腾讯会议或任何窗口,它都能听:对方说话后一两秒,原文和译文就浮在屏幕上;会议结束,自动生成双语字幕视频、会议纪要和待办。实时字幕翻译、纪要、待办和问答都可以直接用<b>你自己的 Claude Code 或 Codex</b>,不用注册 Clarie,不扣 Clarie 额度。
</p>

<h3 align="center"><a href="https://clarie.card0.app/download"><ins>下载 Mac 版</ins></a> &nbsp;·&nbsp; <a href="https://clarie.card0.app/download/windows"><ins>下载 Windows 版</ins></a> &nbsp;·&nbsp; <a href="#从源码构建"><ins>从源码构建 →</ins></a></h3>

<!-- 发布前:换成 15–20 秒演示 GIF/MP4,静态图留作备用。 -->
<p align="center">
  <img src="../assets/readme/hero.webp" alt="Clarie 回放录制的视频并显示双语字幕:上方是日文原句,下方是英文译文" width="960" />
</p>

<p align="center">
  <sub>如果 Clarie 帮你听懂了一场会,点个 ⭐ 能让更多人找到它。</sub>
</p>

## 为什么选 Clarie

- **不进会、不打扰。** 直接从系统抓取窗口和声音。参会名单里不会多出一个机器人,不装插件,不用授权日历。
- **边说边出字幕,不是会后才给逐字稿。** 字幕条浮在任何应用上方,同时显示原文和译文;一句话里中英日混着说也跟得上。
- **你的电脑,你的 AI。** 语音识别默认在本机完成:16 GB 及以上内存的 Apple 芯片 Mac 用 GPU 跑 Whisper(否则用 macOS 自带识别),Windows 用 CPU 跑 SenseVoice。实时翻译、纪要、待办和问答都可以跑在你自己的 Claude Code / Codex 上:Clarie 在整场会议里让智能体保持运行,我们实测用 Claude Code 时,一句译文的第一个字约 0.6 秒出来。也可以用 Clarie 云端(有免费方案)或你自己的 OpenAI 兼容接口。
- **文件归你。** 每场会议存成本地 Markdown,还能导出带字幕的 MP4 和 SRT/ASS。
- **对智能体开放。** 内置 MCP 服务器,Claude Code、Codex、Cursor 等可以读取、更新你的会议和待办。

### 和同类工具比

| | Clarie | Otter | Granola | 飞书妙记 | 通义听悟 |
|---|---|---|---|---|---|
| 能记录什么 | 任何会议软件或窗口,不用机器人进会 | 桌面端不用机器人即可录制;也可以让日历里的 Notetaker 加入 Zoom、Teams、Meet | 任何会议软件,不用机器人进会 | 飞书会议录制、手机录音、上传的音视频文件 | 实时记录、上传的音视频 |
| 翻译 | ✅ 边说边翻译:听懂中英日,字幕可选 17 种语言 | | | 妙记文字可翻译(19 种语言) | ✅ 实时中英互译 |
| 语音识别在本机完成 | ✅ | | | | |
| 笔记存在哪 | 你自己的硬盘:Markdown、MP4、SRT/ASS | | 默认存在 Granola 云端;转写完成后删除音频 | | |
| 开源 | ✅ MIT | | | | |

<sub>空白表示该产品官方页面没有说明,不代表没有这项功能。2026-12-21 按以下官方页面核对:<a href="https://otter.ai">otter.ai</a>、<a href="https://otter.ai/integrations/desktop">Otter 桌面端</a>、<a href="https://www.granola.ai/blog/granola-for-windows-setup-teams-and-zoom-capture-and-what-it-controls">Granola for Windows</a>、<a href="https://www.feishu.cn/content/article/7578773484596153570">飞书妙记</a>、<a href="https://tingwu.aliyun.com/helpcenter/de3d44">通义听悟介绍</a>、<a href="https://tingwu.aliyun.com/helpcenter/d1d179">听悟翻译帮助</a>。如有出入欢迎指正。</sub>

Clarie 能听懂**中文、英文和日文**(一句话里混着说也行),可以翻译成 17 种语言。需要其他口语语言,欢迎[提 Issue](https://github.com/ocplease/clarie/issues)。

## 三步上手

1. **安装**:下载 [Mac 版](https://clarie.card0.app/download)(macOS 15+、Apple 芯片)或 [Windows 版](https://clarie.card0.app/download/windows)(Windows 10/11 64 位)。
2. **选 AI**:装了 Claude Code 或 Codex 且未登录时,实时字幕翻译、纪要、待办和问答直接用它。没有的话,登录 Clarie 云端(免费方案每月约 3 场会议)或配置你自己的 OpenAI 兼容接口。登录后这些工作会交给 Clarie 云端,除非你在设置里选 Claude Code 或 Codex。
3. **开会**:Zoom、Teams、Meet、FaceTime、Slack 一打开麦克风,Clarie 就会问你要不要录。字幕立刻出现,会议结束后纪要和待办自动生成。

## 功能

<table>
<tr>
<td width="50%" valign="middle">

### 三种语言的会议笔记

会后 Clarie 通读整场对话,结合上下文精调每一句,再写出笔记:概要、决策、风险和待确认问题。中文、English、日本語一键切换,笔记可以像普通文档一样直接改。

</td>
<td width="50%">
  <img src="../assets/readme/notes-zh.webp" alt="会议笔记:概要、发布计划、决策、风险和待确认问题" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 双语全文与字幕视频

每一句都有两种语言和说话人,可以搜索;点时间跳到录像对应位置。还能导出烧录了双语字幕的 MP4 和 SRT/ASS 字幕文件。

</td>
<td width="50%">
  <img src="../assets/readme/transcript.webp" alt="双语全文:每句英文原文配日文译文和说话人" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 懂你的待办

每场会议的待办自动提取并换算成日期。Clarie 会了解你的角色和项目,首页只显示需要你处理的事;之后的会议说已经做完,它会自己关掉。

</td>
<td width="50%">
  <img src="../assets/readme/home-zh.webp" alt="首页:今天的待办和本周的会议" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 问 Clarie

问一场或所有会议:「写一封跟进邮件」「这周我欠别人什么?」。回答会链接到具体时间点。装了 Claude Code 或 Codex 就用你自己的智能体,还能帮你改待办和笔记。也可以在设置里选 Gemini CLI、Cursor、OpenCode、Kimi Code 或 GitHub Copilot 来回答和处理会议。

</td>
<td width="50%">
  <img src="../assets/readme/chat.webp" alt="问 Clarie 写跟进邮件,并链接到会议中的时间点" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 连接你的 AI 智能体

内置 MCP 服务器,让 Claude Code、Codex、Claude Desktop、Cursor 等读取和更新你的会议、决策和待办。权限可选读写、只读或关闭。

</td>
<td width="50%">
  <img src="../assets/readme/connect.webp" alt="连接页:Claude Code、Codex、Claude Desktop 和 Cursor" width="100%" />
</td>
</tr>
</table>

**还有这些:**

- **实时字幕条**:原文和译文浮在任何应用上方,只比说话人慢一两秒,一句话里混着说也跟得上。
- **任何会议软件**:直接从系统抓取窗口和声音。没有机器人进会,不用装插件,也不用连日历。
- **自动检测会议**:Zoom、Teams、Meet、FaceTime、Slack 打开麦克风时,屏幕角落弹出小卡片,一点就开始录制。
- **日历提醒**:读取 Mac 上已有的日历,会前弹出「1 分钟后开始 · 加入并录制」。
- **快速笔记**:会议中或平时随手记,Clarie 会把它们整理进纪要。
- **本机语音识别**:Apple 芯片上 Whisper 在本机 GPU 运行,Windows 上实时字幕用 CPU 跑 SenseVoice(跟得上语速),导入的文件用 faster-whisper。云端识别可选。
- **术语表**:加入人名和团队术语,识别和翻译都更准。
- **Markdown 归档**:每场会议保存为一份整洁的 Markdown,包含纪要、待办和完整逐字稿。

---

## 支持的会议软件

<p>
  <kbd><img src="../assets/apps/zoom.png" alt="" width="16" valign="middle" /> Zoom</kbd> &nbsp;
  <kbd><img src="../assets/apps/teams.png" alt="" width="16" valign="middle" /> Microsoft Teams</kbd> &nbsp;
  <kbd><img src="../assets/apps/meet.png" alt="" width="16" valign="middle" /> Google Meet</kbd> &nbsp;
  <kbd><img src="../assets/apps/slack.svg" alt="" width="16" valign="middle" /> Slack Huddles</kbd> &nbsp;
  <kbd><img src="../assets/apps/webex.png" alt="" width="16" valign="middle" /> Webex</kbd> &nbsp;
  <kbd><img src="../assets/apps/lark.png" alt="" width="16" valign="middle" /> 飞书 / Lark</kbd> &nbsp;
  <kbd>腾讯会议</kbd> &nbsp;
  <kbd>FaceTime</kbd> &nbsp;
  <kbd>+ 任意窗口或浏览器标签页</kbd>
</p>

---

## 支持的智能体

直接用你电脑上的智能体,用你自己的账户,不扣额度。

<p>
  <kbd><img src="../assets/agents/claude-code.svg" alt="" width="16" valign="middle" /> Claude Code</kbd> &nbsp;
  <kbd><img src="../assets/agents/codex.svg" alt="" width="16" valign="middle" /> Codex</kbd>
</p>

也可以通过 MCP 连接:

<p>
  <kbd><img src="../assets/agents/claude-desktop.svg" alt="" width="16" valign="middle" /> Claude Desktop</kbd> &nbsp;
  <kbd><img src="../assets/agents/cursor.svg" alt="" width="16" valign="middle" /> Cursor</kbd> &nbsp;
  <kbd><img src="../assets/agents/gemini.svg" alt="" width="16" valign="middle" /> Gemini CLI</kbd> &nbsp;
  <kbd><img src="../assets/agents/windsurf.svg" alt="" width="16" valign="middle" /> Windsurf</kbd> &nbsp;
  <kbd><img src="../assets/agents/kimi.svg" alt="" width="16" valign="middle" /> Kimi</kbd> &nbsp;
  <kbd><img src="../assets/agents/workbuddy.svg" alt="" width="16" valign="middle" /> WorkBuddy</kbd> &nbsp;
  <kbd><img src="../assets/agents/doubao.svg" alt="" width="16" valign="middle" /> 豆包</kbd> &nbsp;
  <kbd><img src="../assets/agents/deepseek.svg" alt="" width="16" valign="middle" /> DeepSeek</kbd> &nbsp;
  <kbd>+ 任意支持 MCP 的应用</kbd>
</p>

---

## 安装

- **macOS**:[下载 Clarie.dmg](https://clarie.card0.app/download)。需要 macOS 15+、Apple 芯片(M1 及以上)。
- **Windows**:[下载 Clarie-Setup.exe](https://clarie.card0.app/download/windows)。需要 Windows 10 / 11(64 位)、8 GB 内存,不需要管理员权限。

应用内自动更新。有 Claude Code 或 Codex 的话,实时翻译字幕、纪要、待办和问答都不用登录(已登录的用户在设置里选择);没有的话,用 Clarie 云端(免费方案每月约 3 场会议)或你自己的 OpenAI 兼容接口。

---

## 从源码构建

### macOS

需要 Xcode Command Line Tools 和 [uv](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/ocplease/clarie.git
cd clarie
./build.sh          # Python 虚拟环境、原生辅助程序和开发版 Clarie.app
open Clarie.app
```

重新编译会改变应用签名,macOS 会再次请求屏幕录制权限。

### Windows

需要 PowerShell 7、[uv](https://docs.astral.sh/uv/)、.NET SDK 和 Inno Setup 6。

```powershell
./windows/package.ps1    # 生成 dist-win/Clarie-Setup.exe
```

架构和各功能的实现见 [开发者笔记](../development.md)。

---

## 常见问题

<details>
<summary><b>真的免费吗?哪些东西会上云?</b></summary>

应用以 MIT 许可证开源。语音识别默认在本机完成(16 GB 及以上内存的 Apple 芯片 Mac 用 Whisper,否则用 macOS 自带识别;Windows 用 SenseVoice),云端识别可选。如果你登录了付费方案、电脑又跑不快 Whisper 或 SenseVoice,Clarie 会优先提供云端识别;开始录制时可以切换。实时字幕翻译、纪要、待办和问答都可以用你自己的 Claude Code 或 Codex(用现有订阅,不扣 Clarie 额度);已登录 Clarie 云端的话,请在设置里选择它们。做实时字幕时,Clarie 在会议开始时启动智能体并让它保持运行;我们实测用 Claude Code 时,一句译文的第一个字约 0.6 秒出来。智能体来不及翻的句子,会交给 Clarie 云端(免费方案每月约 3 场会议)或你自己的 OpenAI 兼容接口(`MP_LLM_*` 环境变量,见 [CONTRIBUTING.md](../../CONTRIBUTING.md)),前提是你有其中之一。设置里可选的其他智能体不能在句子之间保持运行,所以实时字幕会改用 Clarie 云端或你的接口(有的话)。智能体、Clarie 云端和接口都没有时,实时字幕只显示原文,译文在会后生成。使用 Clarie 云端时,处理会议(每小时 15 额度)、云端语音识别和额外语言的纪要会消耗额度。

负责 AI 工作的一方(Claude Code、Codex、你的接口或 Clarie 云端)会收到逐字稿文字,默认还会收到会议窗口截图(用来识别说话人名字)。Claude Code 和 Codex 会把它们发送到各自的服务。截图可以在设置里关闭(「从会议画面识别说话人」)。
</details>

<details>
<summary><b>其他参会人会看到什么吗?</b></summary>

不会。没有任何东西加入会议,也不会往会议软件里装东西。但录制前请告知与会者,并遵守公司规定和当地法律。
</details>

<details>
<summary><b>支持 Intel Mac 或 Linux 吗?</b></summary>

下载版只支持 Apple 芯片(M1 及以上)。Intel Mac 可以[从源码构建](#从源码构建),语音识别会使用 macOS 自带识别。Linux 暂未支持,欢迎贡献。
</details>

<details>
<summary><b>支持哪些语言?</b></summary>

能听懂:中文、英文、日文,支持混说。字幕和纪要:简体中文、繁體中文、English、日本語、한국어、Español、Français、Deutsch、Português、Italiano、Русский、العربية、हिन्दी、ไทย、Tiếng Việt、Bahasa Indonesia、Türkçe。
</details>

## 隐私

- 语音识别默认在本机完成(登录付费方案且电脑跑不快本机识别时,Clarie 会优先提供云端识别,开始录制时可以选择)。实时翻译用的识别文字,以及纪要、待办和问答用的逐字稿和默认开启的会议窗口截图(用于识别说话人,可在设置里关闭),都发送给负责 AI 工作的一方:Claude Code 或 Codex(使用它们各自的服务)、你的接口或 Clarie 云端。
- 录像、逐字稿和纪要保存在本机 `~/MeetingPilot-Data` 和你的归档文件夹。
- 录制前请确认符合公司和与会者的规定。

## 社区与支持

- **问题与建议**:[提交 Issue](https://github.com/ocplease/clarie/issues)。
- **安全问题**:见 [SECURITY.md](../../SECURITY.md),请不要在公开 Issue 里报告漏洞。
- **支持我们**:给仓库点个 [Star](https://github.com/ocplease/clarie) 关注新版本,也欢迎推荐给经常开外语会的朋友。

## 参与贡献

欢迎提交 Pull Request,开始前请阅读 [CONTRIBUTING.md](../../CONTRIBUTING.md)。

## 许可证

Clarie 以 [MIT 许可证](../../LICENSE) 开源。Clarie 的名称和标志不在许可范围内。
