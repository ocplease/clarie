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

<h2 align="center">どの会議アプリにも、リアルタイム翻訳字幕を。<br/>終わったら議事録と To-do。ボットは会議に参加しません。</h2>

<p align="center">
  Clarie は <b>macOS と Windows</b> 向けの無料・オープンソースのデスクトップアプリです。Zoom、Teams、Meet、Feishu、Tencent Meeting など、どのウィンドウの音声でも聞き取り、話し手から 1〜2 秒遅れで原文と訳文を表示します。通話が終わると、二か国語字幕付きの動画、議事録、To-do にまとめます。リアルタイム字幕の翻訳・議事録・To-do・チャットは<b>手元の Claude Code や Codex</b> で動かせるので、Clarie のアカウントもクレジットも要りません。
</p>

<h3 align="center"><a href="https://clarie.card0.app/download"><ins>Mac 版をダウンロード</ins></a> &nbsp;·&nbsp; <a href="https://clarie.card0.app/download/windows"><ins>Windows 版をダウンロード</ins></a> &nbsp;·&nbsp; <a href="#ソースからビルド"><ins>ソースからビルド →</ins></a></h3>

<!-- 公開前に:15〜20 秒のデモ GIF/MP4 に差し替え。静止画は予備として残す。 -->
<p align="center">
  <img src="../assets/readme/hero.webp" alt="Clarie で録画した動画を二か国語字幕付きで再生:上に日本語の原文、下に英語の訳文" width="960" />
</p>

<p align="center">
  <sub>Clarie で会議についていけたら、⭐ をもらえると他の人にも届きやすくなります。</sub>
</p>

## Clarie の特長

- **会議に何も参加しません。** OS からウィンドウと音声を直接取り込むので、参加者一覧にボットは現れず、プラグインもカレンダー連携も不要です。
- **話している最中に字幕。会議後の文字起こしだけではありません。** どのアプリの上にも字幕バーが浮かび、原文と訳文を表示。途中で言語が切り替わっても追従します。
- **あなたのマシン、あなたの AI。** 音声認識は既定でデバイス上で動きます。メモリ 16 GB 以上の Apple シリコン Mac では Whisper を GPU で(それ以外は macOS 内蔵の認識機能)、Windows では SenseVoice を CPU で実行します。リアルタイム翻訳・議事録・To-do・チャットは手元の Claude Code や Codex で動かせます。Clarie は会議の間エージェントを起動したままにするので、私たちの計測では Claude Code で訳文の最初の文字が約 0.6 秒で出ます。Clarie クラウド(無料プランあり)やご自身の OpenAI 互換エンドポイントも使えます。
- **ファイルはあなたのもの。** 会議ごとにローカルの Markdown として保存され、字幕付き MP4 と SRT/ASS も書き出せます。
- **エージェントに開かれています。** 内蔵 MCP サーバーで、Claude Code、Codex、Cursor などが会議や To-do を読み書きできます。

### 他のツールとの比較

| | Clarie | Otter | Granola | Feishu 妙記 | 通義聴悟 |
|---|---|---|---|---|---|
| 記録できるもの | どの会議アプリ・ウィンドウでも、ボットなし | デスクトップアプリはボットなしで録音。カレンダー連携の Notetaker を Zoom、Teams、Meet に参加させることも可能 | どの会議アプリでも、ボットなし | Feishu 会議の録画、スマホ録音、アップロードした音声・動画 | リアルタイム記録、アップロードした音声・動画 |
| 翻訳 | ✅ 話しながらリアルタイム:英・中・日を聞き取り、字幕は 17 言語 | | | 妙記の文字起こしを翻訳(19 言語) | ✅ 中国語 ↔ 英語のリアルタイム翻訳 |
| 音声認識をデバイス上で実行 | ✅ | | | | |
| ノートの保存先 | 自分のディスク:Markdown、MP4、SRT/ASS | | 既定は Granola のクラウド。音声は文字起こし後に削除 | | |
| オープンソース | ✅ MIT | | | | |

<sub>空欄は公式ページに記載がないことを示し、機能がないという意味ではありません。2026-12-21 に以下の公式ページで確認:<a href="https://otter.ai">otter.ai</a>、<a href="https://otter.ai/integrations/desktop">Otter デスクトップ</a>、<a href="https://www.granola.ai/blog/granola-for-windows-setup-teams-and-zoom-capture-and-what-it-controls">Granola for Windows</a>、<a href="https://www.feishu.cn/content/article/7578773484596153570">Feishu 妙記</a>、<a href="https://tingwu.aliyun.com/helpcenter/de3d44">通義聴悟の紹介</a>、<a href="https://tingwu.aliyun.com/helpcenter/d1d179">聴悟の翻訳ヘルプ</a>。誤りがあればお知らせください。</sub>

Clarie が聞き取れる言語は**英語・中国語・日本語**(文の途中での切り替えも可)で、17 言語に翻訳できます。ほかの話し言葉が必要なら [Issue](https://github.com/ocplease/clarie/issues) でお知らせください。

## クイックスタート

1. **インストール**:[Mac 版](https://clarie.card0.app/download)(macOS 15 以降、Apple シリコン)または [Windows 版](https://clarie.card0.app/download/windows)(Windows 10/11 64 ビット)をダウンロード。
2. **AI を選ぶ**:Claude Code か Codex が入っていて、サインインしていなければ、リアルタイム字幕の翻訳・議事録・To-do・チャットにそれを使います。ない場合は Clarie クラウドにサインイン(無料プランで月約 3 回)するか、ご自身の OpenAI 互換エンドポイントを設定してください。サインイン後は、設定で Claude Code か Codex を選ばない限り、これらは Clarie クラウドが行います。
3. **会議に参加**:Zoom、Teams、Meet、FaceTime、Slack がマイクを使い始めると、Clarie が録画を提案します。字幕はすぐに表示され、通話が終わると議事録と To-do が届きます。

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

1 つの会議にも、すべての会議にも質問できます(「フォローアップメールを書いて」「今週やることは?」)。回答は該当する場面にリンクします。Claude Code や Codex があればそれを使い、To-do や議事録の更新もできます。設定で Gemini CLI、Cursor、OpenCode、Kimi Code、GitHub Copilot を選び、回答や会議の処理を任せることもできます。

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

パソコンにあるエージェントをそのまま使います。ご自身のアカウントで、クレジットは不要です。

<p>
  <kbd><img src="../assets/agents/claude-code.svg" alt="" width="16" valign="middle" /> Claude Code</kbd> &nbsp;
  <kbd><img src="../assets/agents/codex.svg" alt="" width="16" valign="middle" /> Codex</kbd>
</p>

MCP でも連携できます:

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

アプリ内で自動更新されます。Claude Code か Codex があれば、リアルタイム翻訳字幕・議事録・To-do・チャットはサインイン不要です(サインイン済みの場合は設定で選択)。ない場合は Clarie クラウド(無料プランで月約 3 回)か、ご自身の OpenAI 互換エンドポイントを使います。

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

## よくある質問

<details>
<summary><b>本当に無料? クラウドで動くのは何?</b></summary>

アプリは MIT ライセンスです。音声認識は既定でデバイス上で動きます(メモリ 16 GB 以上の Apple シリコン Mac では Whisper、それ以外は macOS 内蔵の認識機能、Windows では SenseVoice)。クラウド認識は任意です。有料プランにサインインしていて、パソコンで Whisper や SenseVoice を十分速く動かせない場合は、クラウド認識が最初に提案されます。録画開始時に切り替えられます。リアルタイム字幕の翻訳・議事録・To-do・チャットは手元の Claude Code や Codex(既存のサブスクリプションのまま、Clarie のクレジット不要)で動かせます。Clarie クラウドにサインインしている場合は設定で選んでください。リアルタイム字幕では、会議の開始時にエージェントを起動して動かし続けます。私たちの計測では Claude Code で訳文の最初の文字が約 0.6 秒で出ます。エージェントが間に合わなかった行は、Clarie クラウド(無料プランで月約 3 回)かご自身の OpenAI 互換エンドポイント(`MP_LLM_*` 環境変数、[CONTRIBUTING.md](../../CONTRIBUTING.md) 参照)があればそちらに送られます。設定で選べるその他のエージェントは行の間で動き続けられないため、リアルタイム字幕には Clarie クラウドかエンドポイント(あれば)を使います。エージェントも Clarie クラウドもエンドポイントもない場合、リアルタイム字幕は原文のみで、訳文は通話後に作られます。Clarie クラウドでは、会議の処理(1 時間あたり 15 クレジット)、クラウド音声認識、追加言語の議事録にクレジットを使います。

AI の処理を担うもの(Claude Code、Codex、ご自身のエンドポイント、Clarie クラウド)には書き起こしのテキストと、既定では話者名を読み取るための会議ウィンドウのスクリーンショットが送られます。Claude Code と Codex はそれぞれのサービスに送信します。スクリーンショットは設定(「会議画面から話者を判別」)でオフにできます。
</details>

<details>
<summary><b>会議の他の参加者に何か見えますか?</b></summary>

いいえ。会議には何も参加せず、会議アプリに何もインストールしません。ただし録音することは参加者に伝え、会社の規則や現地の法律を守ってください。
</details>

<details>
<summary><b>Intel Mac や Linux で動きますか?</b></summary>

ダウンロード版は Apple シリコン(M1 以降)専用です。Intel Mac では[ソースからビルド](#ソースからビルド)でき、音声認識には macOS 内蔵の認識機能を使います。Linux は未対応で、コントリビュートを歓迎します。
</details>

<details>
<summary><b>対応言語は?</b></summary>

聞き取り:英語・中国語・日本語(混在も可)。字幕と議事録:简体中文、繁體中文、English、日本語、한국어、Español、Français、Deutsch、Português、Italiano、Русский、العربية、हिन्दी、ไทย、Tiếng Việt、Bahasa Indonesia、Türkçe。
</details>

## プライバシー

- 音声認識は既定でデバイス上で動きます(有料プランにサインインしていて、パソコンでローカル認識を十分速く動かせない場合は、クラウド認識が最初に提案されます。録画開始時に選べます)。リアルタイム翻訳用に認識したテキストと、議事録・To-do・チャット用の書き起こし、既定で有効な会議ウィンドウのスクリーンショット(話者名の読み取り用、設定でオフにできます)は、AI の処理を担うもの(Claude Code や Codex はそれぞれのサービス、ご自身のエンドポイント、Clarie クラウド)へ送られます。
- 録画、書き起こし、議事録はローカルの `~/MeetingPilot-Data` とアーカイブフォルダに保存されます。
- 録画の前に、会社や参加者のルールで許可されているか確認してください。

## コミュニティとサポート

- **不具合・要望**:[Issue を作成](https://github.com/ocplease/clarie/issues)してください。
- **セキュリティ**:[SECURITY.md](../../SECURITY.md) を参照してください。脆弱性は公開 Issue で報告しないでください。
- **応援**:[Star](https://github.com/ocplease/clarie) でリリースをフォローし、外国語の会議に出ている友人にも紹介してください。

## コントリビュート

Pull Request を歓迎します。始める前に [CONTRIBUTING.md](../../CONTRIBUTING.md) をお読みください。

## ライセンス

Clarie は [MIT ライセンス](../../LICENSE)で公開されています。Clarie の名称とロゴはライセンスの対象外です。
