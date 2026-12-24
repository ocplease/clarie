<h1 align="center">
  <a href="https://clarie.card0.app"><img src="docs/assets/logo.png" alt="Clarie" width="64" valign="middle" /></a> Clarie
</h1>

<p align="center">
  <a href="https://github.com/ocplease/clarie"><img src="https://img.shields.io/github/stars/ocplease/clarie?style=flat&amp;label=%E2%98%85&amp;color=4f6b10" alt="GitHub stars" /></a>
  <img src="https://img.shields.io/badge/license-MIT-4f6b10?style=flat" alt="License: MIT" />
  <img src="https://img.shields.io/badge/macOS%20%7C%20Windows-4493F8?style=flat-square" alt="Supported platforms: macOS and Windows" />
  <a href="https://github.com/ocplease/clarie/actions/workflows/windows.yml"><img src="https://github.com/ocplease/clarie/actions/workflows/windows.yml/badge.svg" alt="Windows build" /></a>
</p>

<p align="center">
  <sub><a href="docs/readme/README.zh-CN.md">中文</a> · <a href="docs/readme/README.ja.md">日本語</a></sub>
</p>

<h2 align="center">Live translated subtitles for any meeting app.<br/>Minutes and to-dos when it ends. No bot joins the call.</h2>

<p align="center">
  Clarie is a free, open-source desktop app for <b>macOS and Windows</b>. It listens to Zoom, Teams, Meet, Feishu, Tencent Meeting or any other window, shows the original and the translation a second or two behind the speaker, and turns the call into a bilingual subtitled video, minutes and to-dos. Live subtitle translation, minutes, to-dos and chat can run on <b>your own Claude Code or Codex</b>, with no Clarie account and no Clarie credits.
</p>

<h3 align="center"><a href="https://clarie.card0.app/download"><ins>Download for Mac</ins></a> &nbsp;·&nbsp; <a href="https://clarie.card0.app/download/windows"><ins>Download for Windows</ins></a> &nbsp;·&nbsp; <a href="#build-from-source"><ins>Build from source →</ins></a></h3>

<!-- TODO before launch: replace this still with a 15–20 s demo GIF/MP4.
     GitHub plays an MP4 dragged into the README editor inline; keep a still as fallback. -->
<p align="center">
  <img src="docs/assets/readme/hero.webp" alt="Clarie playing back a recorded video with bilingual subtitles: the Japanese line on top and its English translation below" width="960" />
</p>

<p align="center">
  <sub>If Clarie helps you follow a meeting, a ⭐ helps other people find it.</sub>
</p>

## Why Clarie

- **Nothing joins your call.** Clarie captures a window and its audio from the OS. No bot in the participant list, no plugin, no calendar access needed.
- **Subtitles while people talk, not a transcript afterwards.** A floating bar shows the original and the translation over any app, even when a speaker switches languages mid-sentence.
- **Your machine, your AI.** Speech recognition runs on your device by default: Whisper on the GPU of Apple silicon Macs with 16 GB or more (otherwise the built-in macOS recognizer), SenseVoice on the CPU on Windows. Live translation, minutes, to-dos and chat can run on your own Claude Code or Codex: Clarie keeps the agent running for the whole meeting, and with Claude Code the first word of a translated line arrives in about 0.6 s in our tests. Clarie cloud (free plan) or your own OpenAI-compatible endpoint work too.
- **Plain files you own.** Every meeting is saved locally as Markdown, with an MP4 and SRT/ASS subtitles you can export.
- **Open to your agents.** A built-in MCP server lets Claude Code, Codex, Cursor and others read and update your meetings and to-dos.

### How it compares

| | Clarie | Otter | Granola | Feishu Minutes | Tongyi Tingwu |
|---|---|---|---|---|---|
| What it records | Any meeting app or window, no bot | Desktop app records without a bot; a calendar notetaker can also join Zoom, Teams and Meet | Any meeting app, no bot | Feishu Meetings recordings, phone recordings, uploaded files | Live recording, uploaded audio and video |
| Translation | ✅ Live, while people talk: hears English, Chinese, Japanese; subtitles in 17 languages | | | Translates Minutes transcripts (19 languages) | ✅ Real-time Chinese ↔ English |
| Speech recognition on your own device | ✅ | | | | |
| Where notes are kept | Your disk: Markdown, MP4, SRT/ASS | | Granola's cloud by default; audio deleted after transcription | | |
| Open source | ✅ MIT | | | | |

<sub>An empty cell means the product's official pages don't say; it is not a claim that the feature is missing. Checked 2026-12-21 against <a href="https://otter.ai">otter.ai</a>, <a href="https://otter.ai/integrations/desktop">Otter desktop</a>, <a href="https://www.granola.ai/blog/granola-for-windows-setup-teams-and-zoom-capture-and-what-it-controls">Granola for Windows</a>, <a href="https://www.feishu.cn/content/article/7578773484596153570">Feishu Minutes</a>, <a href="https://tingwu.aliyun.com/helpcenter/de3d44">Tingwu overview</a> and <a href="https://tingwu.aliyun.com/helpcenter/d1d179">Tingwu translation help</a>. Corrections welcome.</sub>

Clarie hears **English, Chinese and Japanese** (and switches between them mid-sentence) and translates into 17 languages. If you need another spoken language, please [open an issue](https://github.com/ocplease/clarie/issues).

## Quick start

1. **Install**: download for [Mac](https://clarie.card0.app/download) (macOS 15+, Apple silicon) or [Windows](https://clarie.card0.app/download/windows) (10/11, 64-bit).
2. **Pick your AI**: if Claude Code or Codex is installed and you are not signed in, Clarie uses it for live subtitle translation, minutes, to-dos and chat. Without them, sign in to Clarie cloud (free plan: about three meetings a month) or set your own OpenAI-compatible endpoint. Once signed in, Clarie cloud does this work unless you pick Claude Code or Codex in Settings.
3. **Join any meeting**: when Zoom, Teams, Meet, FaceTime or Slack turns on the mic, Clarie offers to record. Subtitles appear right away; minutes and to-dos arrive when the call ends.

## Features

<table>
<tr>
<td width="50%" valign="middle">

### Minutes in Three Languages

After the call, Clarie re-reads the whole conversation and refines every line in context. Then it writes the notes: summary, decisions, risks and open questions. Switch between English, 中文 and 日本語 with one click, and edit the notes like any document.

</td>
<td width="50%">
  <img src="docs/assets/readme/notes.webp" alt="Meeting notes with summary, release schedule, decisions, risks and open questions" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### Bilingual Transcript & Video

Every line in two languages, with who said it, searchable. Click a time to jump to that moment in the recording. Export the meeting as an MP4 with the subtitles burned in, plus SRT/ASS files.

</td>
<td width="50%">
  <img src="docs/assets/readme/transcript.webp" alt="Bilingual transcript: each English line with its Japanese translation and the speaker's name" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### To-dos That Know What Matters to You

Action items are pulled out of every meeting and dated. Clarie learns your role and projects, so the home page shows only what needs you, and it closes to-dos on its own when a later meeting says they're done.

</td>
<td width="50%">
  <img src="docs/assets/readme/home.webp" alt="Home page with today's to-dos and the week's meetings" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### Ask Clarie

Ask one meeting or all of them: "write a follow-up email", "what do I owe people this week?". Answers link to the exact moment. It uses your own Claude Code or Codex when you have them, and can update to-dos and notes for you. You can also pick Gemini CLI, Cursor, OpenCode, Kimi Code or GitHub Copilot for answers and for meeting processing (Settings).

</td>
<td width="50%">
  <img src="docs/assets/readme/chat.webp" alt="Ask Clarie writing a follow-up email with links to moments in the meeting" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### Connect Your AI Agents

A built-in MCP server lets Claude Code, Codex, Claude Desktop, Cursor and more read and update your meetings, decisions and to-dos. You choose read & write, read only or off.

</td>
<td width="50%">
  <img src="docs/assets/readme/connect.webp" alt="The Connect page with Claude Code, Codex, Claude Desktop and Cursor" width="100%" />
</td>
</tr>
</table>

**Also in the box:**

- **Live subtitle bar**: original and translation float over any app, a second or two behind the speaker, even when people switch languages mid-sentence.
- **Any meeting app**: Clarie captures a window and its audio straight from the OS. No bot joins the call, and there are no plugins or calendar setup.
- **Meeting detection**: when Zoom, Teams, Meet, FaceTime or Slack starts using the microphone, a small card offers to start recording.
- **Calendar reminders**: get a "starts in 1 minute · Join & record" prompt from the calendars already on your Mac.
- **Quick notes**: jot notes during a meeting or on their own, and Clarie folds them into the minutes.
- **On-device speech recognition**: on Apple silicon, Whisper runs locally on the GPU, and Windows uses SenseVoice on the CPU for live subtitles (fast enough to keep up with speech) and faster-whisper for imported files. Cloud recognition is optional.
- **Your glossary**: add names and team jargon so they're recognized and translated correctly.
- **Markdown archive**: every meeting is saved as a tidy Markdown file with minutes, to-dos and the full transcript.

---

## Works With Any Meeting App

<p>
  <kbd><img src="docs/assets/apps/zoom.png" alt="" width="16" valign="middle" /> Zoom</kbd> &nbsp;
  <kbd><img src="docs/assets/apps/teams.png" alt="" width="16" valign="middle" /> Microsoft Teams</kbd> &nbsp;
  <kbd><img src="docs/assets/apps/meet.png" alt="" width="16" valign="middle" /> Google Meet</kbd> &nbsp;
  <kbd><img src="docs/assets/apps/slack.svg" alt="" width="16" valign="middle" /> Slack Huddles</kbd> &nbsp;
  <kbd><img src="docs/assets/apps/webex.png" alt="" width="16" valign="middle" /> Webex</kbd> &nbsp;
  <kbd><img src="docs/assets/apps/lark.png" alt="" width="16" valign="middle" /> Lark / Feishu</kbd> &nbsp;
  <kbd>Tencent Meeting</kbd> &nbsp;
  <kbd>FaceTime</kbd> &nbsp;
  <kbd>+ any window or browser tab</kbd>
</p>

---

## Supported Agents

Uses the agent already on your computer, with your own account and no credits.

<p>
  <kbd><img src="docs/assets/agents/claude-code.svg" alt="" width="16" valign="middle" /> Claude Code</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/codex.svg" alt="" width="16" valign="middle" /> Codex</kbd>
</p>

Also connects over MCP:

<p>
  <kbd><img src="docs/assets/agents/claude-desktop.svg" alt="" width="16" valign="middle" /> Claude Desktop</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/cursor.svg" alt="" width="16" valign="middle" /> Cursor</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/gemini.svg" alt="" width="16" valign="middle" /> Gemini CLI</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/windsurf.svg" alt="" width="16" valign="middle" /> Windsurf</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/kimi.svg" alt="" width="16" valign="middle" /> Kimi</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/workbuddy.svg" alt="" width="16" valign="middle" /> WorkBuddy</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/doubao.svg" alt="" width="16" valign="middle" /> Doubao</kbd> &nbsp;
  <kbd><img src="docs/assets/agents/deepseek.svg" alt="" width="16" valign="middle" /> DeepSeek</kbd> &nbsp;
  <kbd>+ any MCP app</kbd>
</p>

---

## Install

- **macOS**: [Download Clarie.dmg](https://clarie.card0.app/download). Needs macOS 15+ on Apple silicon (M1 or newer).
- **Windows**: [Download Clarie-Setup.exe](https://clarie.card0.app/download/windows). Needs Windows 10 or 11 (64-bit) and 8 GB of memory. No administrator rights are needed.

Clarie updates itself in the app. With Claude Code or Codex, live translated subtitles, minutes, to-dos and chat need no sign-in (signed-in users choose them in Settings). Without them, use Clarie cloud (free plan: about three meetings a month) or your own OpenAI-compatible endpoint.

---

## Build From Source

### macOS

You need the Xcode Command Line Tools and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ocplease/clarie.git
cd clarie
./build.sh          # Python venv, native helpers and a dev Clarie.app
open Clarie.app
```

Rebuilding changes the app's signature, so macOS will ask for Screen Recording permission again.

### Windows

You need PowerShell 7, [uv](https://docs.astral.sh/uv/), the .NET SDK and Inno Setup 6. Then run:

```powershell
./windows/package.ps1    # dist-win/Clarie-Setup.exe
```

See [docs/development.md](docs/development.md) for the architecture and how each feature works.

---

## FAQ

<details>
<summary><b>Is it really free? What runs in the cloud?</b></summary>

The app is MIT-licensed. Speech recognition runs on your device by default (Whisper on Apple silicon Macs with 16 GB or more, otherwise the built-in macOS recognizer; SenseVoice on Windows); cloud recognition is optional. If you are signed in to a paid plan and your computer can't run Whisper or SenseVoice quickly, Clarie offers cloud recognition first; you can switch it when you start recording. Live subtitle translation, minutes, to-dos and chat can run on your own Claude Code or Codex (your existing subscription, no Clarie credits); if you are signed in to Clarie cloud, pick them in Settings. For live subtitles Clarie starts the agent when the meeting starts and keeps it running; with Claude Code the first word of a translated line arrives in about 0.6 s in our tests. A line the agent can't translate in time goes to Clarie cloud (free plan: about three meetings a month) or your own OpenAI-compatible endpoint (`MP_LLM_*` variables, see [CONTRIBUTING.md](CONTRIBUTING.md)), when you have one. The other agents you can pick in Settings don't stay running between lines, so for live subtitles Clarie uses Clarie cloud or your endpoint instead, when you have one. With no agent, Clarie cloud or endpoint, live subtitles show the original language and the translation arrives after the call. On Clarie cloud, processing a meeting (15 credits per hour), cloud speech recognition and minutes in extra languages use credits.

Whatever does the AI work (Claude Code, Codex, your endpoint or Clarie cloud) receives the transcript text and, by default, screenshots of the meeting window used to read speakers' names. Claude Code and Codex send it to their own services. You can turn the screenshots off in Settings ("Identify speakers from the meeting window").
</details>

<details>
<summary><b>Do the other people in the meeting see anything?</b></summary>

No. Nothing joins the call and nothing is installed in the meeting app. You are still responsible for telling people you record: check your company's rules and local law.
</details>

<details>
<summary><b>Does it work on Intel Macs or Linux?</b></summary>

The download is for Apple silicon (M1 or newer) only. On an Intel Mac you can [build from source](#build-from-source); speech recognition then uses the built-in macOS recognizer. Linux isn't supported; contributions are welcome.
</details>

<details>
<summary><b>Which languages?</b></summary>

Spoken: English, Chinese and Japanese, including switching between them. Subtitles and minutes: Simplified and Traditional Chinese, English, Japanese, Korean, Spanish, French, German, Portuguese, Italian, Russian, Arabic, Hindi, Thai, Vietnamese, Indonesian and Turkish.
</details>

## Privacy

- Speech recognition runs on your device by default (signed in to a paid plan on a computer that can't run it quickly, Clarie offers cloud recognition first; you choose when you start recording). Recognized text for live translation, and for minutes, to-dos and chat the transcript and, by default, meeting-window screenshots (for speakers' names; can be turned off in Settings), go to the AI that does the work: Claude Code or Codex (which use their own services), your endpoint or Clarie cloud.
- Recordings, transcripts and minutes are stored locally in `~/MeetingPilot-Data` and your archive folder.
- Check that recording is allowed by your company and by the people in the meeting before you record.

## Community & Support

- **Bugs & ideas**: [open an issue](https://github.com/ocplease/clarie/issues).
- **Security**: see [SECURITY.md](SECURITY.md). Please don't report vulnerabilities in public issues.
- **Show support**: [star the repo](https://github.com/ocplease/clarie) to follow releases, and tell a friend who sits in meetings in a second language.

## Contributing

Pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) to get set up.

<a href="https://github.com/ocplease/clarie/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=ocplease/clarie" alt="Clarie contributors" />
</a>

## License

Clarie is free and open source under the [MIT License](LICENSE). The Clarie name and logo aren't covered by the license. Agent icons in the app come from [lobehub/icons](https://github.com/lobehub/lobe-icons) (MIT).
