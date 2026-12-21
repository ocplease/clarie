<h1 align="center">
  <a href="https://clarie.card0.app/ja/"><img src="../assets/logo.png" alt="Clarie" width="64" valign="middle" /></a> Clarie
</h1>

<p align="center">
  <a href="https://github.com/ocplease/clarie"><img src="https://img.shields.io/github/stars/ocplease/clarie?style=flat&amp;label=%E2%98%85&amp;color=4f6b10" alt="GitHub stars" /></a>
  <img src="https://img.shields.io/badge/license-MIT-4f6b10?style=flat" alt="License: MIT" />
  <img src="https://img.shields.io/badge/macOS%20%7C%20Windows-4493F8?style=flat-square" alt="macOS と Windows に対応" />
</p>

<p align="center">
  <sub><a href="../../README.md">English</a> · <a href="README.zh-CN.md">中文</a></sub>
</p>

<h2 align="center">どの会議も、あなたの言語で。</h2>

<p align="center">
  オープンソース。Clarie は Mac や Windows PC 上の Zoom、Teams、Meet など、あらゆる会議アプリを録画し、相手が話している最中に翻訳字幕を表示します。通話が終われば、バイリンガル字幕付きの動画、議事録、To-do がそろいます。5 つのツールの代わりに、ボタンひとつ。
</p>

<h3 align="center"><a href="https://clarie.card0.app/download"><ins>Mac 版をダウンロード</ins></a> &nbsp;·&nbsp; <a href="https://clarie.card0.app/download/windows"><ins>Windows 版をダウンロード</ins></a> &nbsp;·&nbsp; <a href="#ソースからビルド"><ins>ソースからビルド →</ins></a></h3>

<p align="center">
  <img src="../assets/readme/live.webp" alt="週次プロダクト定例を録画中の Clarie:最新の行が上に大きく、その下に英語と日本語の過去の行と訳文、自分のメモ" width="960" />
</p>

## 機能

<table>
<tr>
<td width="50%" valign="middle">

### 3 言語の議事録

通話後、会話全体を読み直して一行ずつ文脈に沿って仕上げ、要約・決定事項・リスク・未解決の質問をまとめます。English・中文・日本語をワンクリックで切り替えられ、普通の文書のように編集できます。

</td>
<td width="50%">
  <img src="../assets/readme/notes-ja.webp" alt="要約、リリース予定、決定事項、リスク、未解決の質問を含む議事録" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### 二言語の書き起こしと動画

すべての行が二言語と話者名付きで、検索できます。時刻をクリックすると録画のその場面へ移動します。二言語字幕を焼き込んだ MP4 と SRT/ASS ファイルも書き出せます。

</td>
<td width="50%">
  <img src="../assets/readme/transcript.webp" alt="二言語の書き起こし:英語の各行に日本語訳と話者名" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### あなたに関係ある To-do だけ

各会議のアクションアイテムを抽出し、日付に変換します。Clarie はあなたの役割とプロジェクトを学び、ホームには対応が必要なものだけを表示します。後の会議で完了したと分かれば自動で閉じます。

</td>
<td width="50%">
  <img src="../assets/readme/home-ja.webp" alt="今日の To-do と今週の会議が並ぶホーム画面" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### Clarie に聞く

1 つの会議にも、すべての会議にも質問できます(「フォローアップメールを書いて」「今週やることは?」)。回答は該当する場面にリンクします。Claude Code や Codex があればそれを使い、To-do や議事録の更新もできます。

</td>
<td width="50%">
  <img src="../assets/readme/chat.webp" alt="会議の場面へのリンク付きでフォローアップメールを書く Clarie" width="100%" />
</td>
</tr>
<tr>
<td width="50%" valign="middle">

### AI エージェントと連携

内蔵の MCP サーバーで、Claude Code、Codex、Claude Desktop、Cursor などが会議・決定事項・To-do を読み書きできます。読み書き・読み取りのみ・オフを選べます。

</td>
<td width="50%">
  <img src="../assets/readme/connect.webp" alt="Claude Code、Codex、Claude Desktop、Cursor が並ぶ連携ページ" width="100%" />
</td>
</tr>
</table>

**ほかにも:**

- **字幕バー**:原文と訳文があらゆるアプリの上に浮かび、話者から 1〜2 秒遅れで表示。文の途中で言語が変わっても追従します。
- **どの会議アプリでも**:OS からウィンドウと音声を直接キャプチャします。ボットの参加、プラグイン、カレンダー連携は不要です。
- **会議の自動検出**:Zoom、Teams、Meet、FaceTime、Slack がマイクを使い始めると、小さなカードで録画を提案します。
- **カレンダーのリマインダー**:Mac のカレンダーから「1 分後に開始 · 参加して録画」を通知します。
- **クイックノート**:会議中でも普段でもメモを取れて、Clarie が議事録に反映します。
- **端末上の音声認識**:Apple シリコンでは Whisper がローカルの GPU で動き、Windows ではリアルタイム字幕に CPU 上の SenseVoice(発話に追いつく速さ)、取り込んだファイルに faster-whisper を使います。クラウド認識は任意です。
- **用語集**:人名や社内用語を登録すると、認識と翻訳が正確になります。
- **Markdown アーカイブ**:各会議を議事録・To-do・全文書き起こし付きの Markdown として保存します。

---

## 対応している会議アプリ

<p>
  <kbd><img src="../assets/apps/zoom.png" alt="" width="16" valign="middle" /> Zoom</kbd> &nbsp;
  <kbd><img src="../assets/apps/teams.png" alt="" width="16" valign="middle" /> Microsoft Teams</kbd> &nbsp;
  <kbd><img src="../assets/apps/meet.png" alt="" width="16" valign="middle" /> Google Meet</kbd> &nbsp;
  <kbd><img src="../assets/apps/slack.svg" alt="" width="16" valign="middle" /> Slack ハドル</kbd> &nbsp;
  <kbd><img src="../assets/apps/webex.png" alt="" width="16" valign="middle" /> Webex</kbd> &nbsp;
  <kbd><img src="../assets/apps/lark.png" alt="" width="16" valign="middle" /> Lark / Feishu</kbd> &nbsp;
  <kbd>Tencent Meeting</kbd> &nbsp;
  <kbd>FaceTime</kbd> &nbsp;
  <kbd>+ 任意のウィンドウやブラウザのタブ</kbd>
</p>

---

## 対応しているエージェント

Clarie は、パソコンにすでにある AI エージェントを使って動きます。エージェントは自動で見つかります。設定で 1 つ選ぶと、議事録の作成、字幕の翻訳、会議画面からの発言者の読み取り、To-do の更新、質問への回答を行います。ご自身のアカウントで動くため、Clarie へのサインインもクレジットも不要です。

<p>
  <kbd><img src="../assets/agents/claude-code.svg" alt="" width="16" valign="middle" /> Claude Code</kbd> &nbsp;
  <kbd><img src="../assets/agents/codex.svg" alt="" width="16" valign="middle" /> Codex</kbd>
</p>

MCP でほかのエージェントも連携でき、会議・決定事項・To-do を読んだり更新したりできます。

<p>
  <kbd><img src="../assets/agents/claude-desktop.svg" alt="" width="16" valign="middle" /> Claude Desktop</kbd> &nbsp;
  <kbd><img src="../assets/agents/cursor.svg" alt="" width="16" valign="middle" /> Cursor</kbd> &nbsp;
  <kbd><img src="../assets/agents/gemini.svg" alt="" width="16" valign="middle" /> Gemini CLI</kbd> &nbsp;
  <kbd><img src="../assets/agents/windsurf.svg" alt="" width="16" valign="middle" /> Windsurf</kbd> &nbsp;
  <kbd><img src="../assets/agents/kimi.svg" alt="" width="16" valign="middle" /> Kimi</kbd> &nbsp;
  <kbd><img src="../assets/agents/workbuddy.svg" alt="" width="16" valign="middle" /> WorkBuddy</kbd> &nbsp;
  <kbd><img src="../assets/agents/doubao.svg" alt="" width="16" valign="middle" /> Doubao</kbd> &nbsp;
  <kbd><img src="../assets/agents/deepseek.svg" alt="" width="16" valign="middle" /> DeepSeek</kbd> &nbsp;
  <kbd>+ MCP 対応のあらゆるアプリ</kbd>
</p>

---

## インストール

- **macOS**:[Clarie.dmg をダウンロード](https://clarie.card0.app/download)。macOS 15 以降、Apple シリコン(M1 以降)が必要です。
- **Windows**:[Clarie-Setup.exe をダウンロード](https://clarie.card0.app/download/windows)。Windows 10 / 11(64 ビット)、メモリ 8 GB が必要です。管理者権限は不要です。

アプリ内で自動更新されます。Claude Code か Codex があれば、Clarie はサインインなしでそれを使います。ない場合は Clarie クラウドにサインインしてください。無料プランで月に約 3 回の会議を処理できます。

---

## ソースからビルド

### macOS

Xcode Command Line Tools と [uv](https://docs.astral.sh/uv/) が必要です。

```bash
git clone https://github.com/ocplease/clarie.git
cd clarie
./build.sh          # Python 仮想環境、ネイティブヘルパー、開発用 Clarie.app
open Clarie.app
```

再ビルドするとアプリの署名が変わるため、画面収録の許可をもう一度求められます。

### Windows

PowerShell 7、[uv](https://docs.astral.sh/uv/)、.NET SDK、Inno Setup 6 が必要です。

```powershell
./windows/package.ps1    # dist-win/Clarie-Setup.exe を作成
```

アーキテクチャと各機能の仕組みは [開発者ノート(中国語)](../development.md) を参照してください。

---

## プライバシー

- Apple シリコンでは音声認識を Mac 上だけで完結できます。認識したテキストは、翻訳と議事録のために選んだエージェント(ご自身の Claude Code、Codex、または Clarie クラウド)へ送られます。サインインしている場合、会議中のリアルタイム字幕の翻訳には Clarie クラウドを使います。
- 録画、書き起こし、議事録はローカルの `~/MeetingPilot-Data` とアーカイブフォルダに保存されます。
- 録画の前に、会社や参加者のルールで許可されているか確認してください。

## コミュニティとサポート

- **不具合・要望**:[Issue を作成](https://github.com/ocplease/clarie/issues)してください。
- **セキュリティ**:[SECURITY.md](../../SECURITY.md) を参照してください。脆弱性は公開 Issue で報告しないでください。
- **応援**:リポジトリに [Star](https://github.com/ocplease/clarie) をお願いします。

## コントリビュート

Pull Request を歓迎します。始める前に [CONTRIBUTING.md](../../CONTRIBUTING.md) をお読みください。

## ライセンス

Clarie は [MIT ライセンス](../../LICENSE)で公開されています。Clarie の名称とロゴはライセンスの対象外です。
