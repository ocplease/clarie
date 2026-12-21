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

<h2 align="center">每一场会议,都用你的语言听懂。</h2>

<p align="center">
  开源。Clarie 录制 Mac 或 Windows 电脑上的 Zoom、Teams、Meet 或任何会议软件,对方还在说话时就显示翻译字幕。会议一结束,双语字幕视频、会议纪要和待办全部生成。一个按钮,代替五个工具。
</p>

<h3 align="center"><a href="https://clarie.card0.app/download"><ins>下载 Mac 版</ins></a> &nbsp;·&nbsp; <a href="https://clarie.card0.app/download/windows"><ins>下载 Windows 版</ins></a> &nbsp;·&nbsp; <a href="#从源码构建"><ins>从源码构建 →</ins></a></h3>

<p align="center">
  <img src="../assets/readme/live.webp" alt="Clarie 正在录制每周产品同步会:最新一句大字显示在上方,下面是之前的英文、日文句子及译文,以及用户自己的笔记" width="960" />
</p>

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

问一场或所有会议:「写一封跟进邮件」「这周我欠别人什么?」。回答会链接到具体时间点。装了 Claude Code 或 Codex 就用你自己的智能体,还能帮你改待办和笔记。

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

Clarie 通过你电脑上已有的 AI 智能体工作,会自己找到它们:在设置里选一个,它就帮你写纪要、翻译字幕、从会议画面识别发言人、更新待办、回答你的问题。用的是你自己的账户,不需要登录 Clarie,也不消耗额度。

<p>
  <kbd><img src="../assets/agents/claude-code.svg" alt="" width="16" valign="middle" /> Claude Code</kbd> &nbsp;
  <kbd><img src="../assets/agents/codex.svg" alt="" width="16" valign="middle" /> Codex</kbd>
</p>

还可以通过 MCP 连接更多智能体,让它们读取和更新你的会议、决策和待办:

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

应用内自动更新。电脑上有 Claude Code 或 Codex 时 Clarie 直接用它,不需要登录;没有的话登录 Clarie 云端,免费方案每月约可处理 3 场会议。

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

## 隐私

- 在 Apple 芯片上,语音识别可以完全在本机完成。识别出的文字会发送给你选的智能体(你自己的 Claude Code、Codex,或 Clarie 云端)用于翻译和纪要。登录后,会议中的实时字幕翻译使用 Clarie 云端。
- 录像、逐字稿和纪要保存在本机 `~/MeetingPilot-Data` 和你的归档文件夹。
- 录制前请确认符合公司和与会者的规定。

## 社区与支持

- **问题与建议**:[提交 Issue](https://github.com/ocplease/clarie/issues)。
- **安全问题**:见 [SECURITY.md](../../SECURITY.md),请不要在公开 Issue 里报告漏洞。
- **支持我们**:给仓库点个 [Star](https://github.com/ocplease/clarie)。

## 参与贡献

欢迎提交 Pull Request,开始前请阅读 [CONTRIBUTING.md](../../CONTRIBUTING.md)。

## 许可证

Clarie 以 [MIT 许可证](../../LICENSE) 开源。Clarie 的名称和标志不在许可范围内。
