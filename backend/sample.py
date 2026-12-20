"""Built-in sample meeting shown to new users so they can see what Clarie produces (minutes, to-dos, people,
bilingual transcript) before recording anything. It is a fixed, hand-written fixture: no media file, no model call, no credits.
It is seeded once into an empty data folder; the user can remove it, and bring it back from the empty state."""
import datetime, json, os, shutil
import core

SAMPLE_ID = "sample-welcome"
DURATION = 150

# (start, end, English original, Chinese, Japanese)
CUES = [
    (0, 8, "Okay, let's get started. Today we need to lock the launch date for the new dashboard and agree who owns what.",
     "好,我们开始吧。今天要敲定新仪表盘的发布日期,并明确各自的负责事项。",
     "それでは始めましょう。今日は新しいダッシュボードのリリース日を決めて、担当を確認します。"),
    (9, 19, "Engineering is on track. The new export feature is code complete, and we're finishing performance tests this week.",
     "工程进度正常。新的导出功能已经开发完成,本周完成性能测试。",
     "開発は順調です。新しいエクスポート機能はコード完成済みで、今週パフォーマンステストを終えます。"),
    (20, 30, "Great. Maria, where are we on the onboarding screens?",
     "很好。Maria,新手引导页面做得怎么样了?",
     "いいですね。マリア、オンボーディング画面の進み具合はどうですか?"),
    (31, 44, "The designs are done for desktop. I still need to adapt the empty states for mobile. I can finish that by Wednesday.",
     "桌面端的设计已经完成。移动端的空状态还需要适配,我周三之前可以完成。",
     "デスクトップ版のデザインは完了しています。モバイル向けの空状態の調整がまだなので、水曜日までに終えます。"),
    (45, 58, "On QA, I found two blocking bugs in the export flow. Kenji, can you take a look before Friday?",
     "测试方面,我在导出流程里发现了两个阻塞性 bug。Kenji,周五之前你能看一下吗?",
     "QAでは、エクスポートのフローでリリースをブロックするバグを2件見つけました。ケンジ、金曜日までに見てもらえますか?"),
    (59, 66, "Sure, I'll fix both by Thursday and ping you for a retest.",
     "没问题,我周四之前修好这两个,然后通知你复测。",
     "了解です。木曜日までに両方直して、再テストを依頼します。"),
    (67, 82, "Then I propose we launch on November 18th. Any objections? The main risk is the mobile layout slipping.",
     "那我建议 11 月 18 日发布。大家有异议吗?主要风险是移动端布局可能延期。",
     "それでは11月18日にリリースしたいと思います。異論はありますか?主なリスクはモバイルのレイアウトが遅れることです。"),
    (83, 95, "That's fine as long as the copy is final by Monday. Who is writing the release notes?",
     "只要周一前文案定稿就没问题。发布说明由谁来写?",
     "月曜日までに文言が確定すれば問題ありません。リリースノートは誰が書きますか?"),
    (96, 106, "I'll draft the release notes and share them on Monday. Tom, please prepare the regression test checklist.",
     "发布说明我来起草,周一发给大家。Tom,请准备回归测试清单。",
     "リリースノートは私が下書きして月曜日に共有します。トム、回帰テストのチェックリストを用意してください。"),
    (107, 118, "Will do. One open question: do we need sign-off from legal for the new data export wording?",
     "好的。还有一个待确认的问题:新的数据导出文案是否需要法务审核?",
     "了解です。確認したい点が一つ。新しいデータエクスポートの文言に法務の承認は必要でしょうか?"),
    (119, 130, "Good point. I'll check with legal and report back tomorrow.",
     "问得好,我去问一下法务,明天同步结果。",
     "いい指摘です。法務に確認して、明日報告します。"),
    (131, 140, "To wrap up: launch is November 18th, Kenji fixes the bugs by Thursday, and Maria finishes mobile by Wednesday. Thanks, everyone.",
     "总结一下:11 月 18 日发布,Kenji 周四前修复 bug,Maria 周三前完成移动端。谢谢大家。",
     "まとめます。リリースは11月18日、ケンジは木曜日までにバグ修正、マリアは水曜日までにモバイル対応。皆さんありがとうございました。"),
]

_L = {
    "zh": dict(
        title="新仪表盘发布同步会",
        summary=["确定新仪表盘于 11 月 18 日发布", "导出功能开发完成,发现 2 个阻塞性 bug,周四前修复", "移动端空状态周三前完成适配", "数据导出文案是否需要法务审核,待确认"],
        topics=[("开发与测试进度", ["导出功能已完成开发,本周完成性能测试", "QA 在导出流程中发现 2 个阻塞性 bug"]),
                ("设计进度", ["桌面端引导页已完成", "移动端空状态仍在适配"]),
                ("发布计划", ["提议 11 月 18 日发布", "前提:周一前文案定稿"])],
        decisions=["新仪表盘定于 11 月 18 日发布"],
        risks=["移动端布局可能延期,影响发布日期"],
        questions=["数据导出文案是否需要法务审核?"],
        due=dict(thu="周四", wed="周三", mon="周一", tmr="明天", none="未指定"),
        tasks=[("修复导出流程中的 2 个阻塞性 bug,并通知 Tom 复测", "QA 发现的阻塞问题,影响发布"),
               ("完成移动端空状态的适配", "桌面端已完成,移动端是发布风险"),
               ("起草发布说明并在周一分享", "发布前需要对外说明"),
               ("准备回归测试清单", "发布前回归测试"),
               ("向法务确认数据导出文案是否需要审核", "文案涉及数据导出")],
        pri={"high": "高", "mid": "中"},
        roles=dict(Sarah="产品经理(主持)", Kenji="工程", Maria="设计", Tom="测试"),
        inv=dict(Sarah="主持会议,拍板发布日期;负责发布说明并联系法务", Kenji="汇报开发进度,负责修复 2 个阻塞性 bug",
                 Maria="汇报设计进度,负责移动端空状态适配", Tom="汇报测试结果,负责准备回归测试清单"),
        unspec="未指定"),
    "en": dict(
        title="New Dashboard Launch Sync",
        summary=["Launch of the new dashboard set for November 18", "Export feature is code complete; 2 blocking bugs found, to be fixed by Thursday",
                 "Mobile empty states to be adapted by Wednesday", "Whether legal must sign off on the export wording is still open"],
        topics=[("Engineering and QA status", ["Export feature is code complete; performance tests finish this week", "QA found 2 blocking bugs in the export flow"]),
                ("Design status", ["Desktop onboarding screens are done", "Mobile empty states still being adapted"]),
                ("Launch plan", ["Proposed launch date: November 18", "Condition: copy is final by Monday"])],
        decisions=["The new dashboard launches on November 18"],
        risks=["The mobile layout may slip and delay the launch"],
        questions=["Does legal need to sign off on the data export wording?"],
        due=dict(thu="Thursday", wed="Wednesday", mon="Monday", tmr="Tomorrow", none="未指定"),
        tasks=[("Fix the 2 blocking export bugs and ping Tom for a retest", "Blocking issues found by QA that affect the launch"),
               ("Finish adapting the mobile empty states", "Desktop is done; mobile is the launch risk"),
               ("Draft the release notes and share them on Monday", "Needed for the public announcement"),
               ("Prepare the regression test checklist", "Regression testing before launch"),
               ("Check with legal whether the export wording needs sign-off", "The wording covers data export")],
        pri={"high": "高", "mid": "中"},
        roles=dict(Sarah="Product manager (host)", Kenji="Engineering", Maria="Design", Tom="QA"),
        inv=dict(Sarah="Ran the meeting and set the launch date; owns the release notes and the legal check", Kenji="Reported engineering status; owns the 2 blocking bug fixes",
                 Maria="Reported design status; owns the mobile empty states", Tom="Reported QA results; owns the regression checklist"),
        unspec="未指定"),
    "ja": dict(
        title="新ダッシュボード リリース打ち合わせ",
        summary=["新ダッシュボードのリリースを11月18日に決定", "エクスポート機能は開発完了。ブロッカーのバグ2件を木曜日までに修正", "モバイルの空状態は水曜日までに調整",
                 "エクスポート文言に法務の承認が必要かは未確認"],
        topics=[("開発・QAの状況", ["エクスポート機能は開発完了、今週パフォーマンステストを終える予定", "QAがエクスポートのフローでブロッカーのバグを2件発見"]),
                ("デザインの状況", ["デスクトップ版のオンボーディング画面は完了", "モバイル向けの空状態は調整中"]),
                ("リリース計画", ["リリース日は11月18日を提案", "条件:月曜日までに文言を確定"])],
        decisions=["新ダッシュボードを11月18日にリリースする"],
        risks=["モバイルのレイアウトが遅れ、リリース日に影響する可能性"],
        questions=["データエクスポートの文言に法務の承認は必要か?"],
        due=dict(thu="木曜日", wed="水曜日", mon="月曜日", tmr="明日", none="未指定"),
        tasks=[("エクスポートのブロッカーバグ2件を修正し、トムに再テストを依頼する", "QAが見つけたリリースに影響する問題"),
               ("モバイル向け空状態の調整を完了する", "デスクトップ版は完了、モバイルがリリースのリスク"),
               ("リリースノートを下書きして月曜日に共有する", "公開告知に必要"),
               ("回帰テストのチェックリストを用意する", "リリース前の回帰テスト"),
               ("エクスポート文言に承認が必要か法務に確認する", "文言がデータエクスポートに関わる")],
        pri={"high": "高", "mid": "中"},
        roles=dict(Sarah="プロダクトマネージャー(進行)", Kenji="開発", Maria="デザイン", Tom="QA"),
        inv=dict(Sarah="進行役としてリリース日を決定。リリースノートと法務確認を担当", Kenji="開発状況を報告。ブロッカーバグ2件の修正を担当",
                 Maria="デザインの状況を報告。モバイル空状態の調整を担当", Tom="QAの結果を報告。回帰テストのチェックリストを担当"),
        unspec="未指定"),
}

# language-independent part of each to-do: (owner, due key, priority key, timestamp)
_TODO_META = [("Kenji", "thu", "high", "00:45"), ("Maria", "wed", "mid", "00:31"), ("Sarah", "mon", "mid", "01:36"), ("Tom", "none", "mid", "01:36"), ("Sarah", "tmr", "high", "01:59")]
_PEOPLE = ["Sarah", "Kenji", "Maria", "Tom"]


def _minutes(l):
    d = _L[l]
    acts = [{"task": task, "owner": o, "due": d["due"][due], "priority": {"high": "高", "mid": "中"}[pri], "ts": ts, "context": ctx}
            for (task, ctx), (o, due, pri, ts) in zip(d["tasks"], _TODO_META)]
    return {"title": d["title"], "summary": d["summary"], "topics": [{"title": a, "points": b} for a, b in d["topics"]],
            "decisions": [{"text": d["decisions"][0], "ts": "01:07"}], "action_items": acts,
            "risks": [{"text": d["risks"][0], "ts": "01:07"}], "open_questions": [{"text": d["questions"][0], "owner": "Sarah", "ts": "01:47"}],
            "people": [{"name": n, "role": d["roles"][n], "involvement": d["inv"][n], "action_items": sum(1 for a in acts if a["owner"] == n)} for n in _PEOPLE]}


def _dump(sd, name, obj):
    json.dump(obj, open(os.path.join(sd, name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def create():
    sd = core.sdir(SAMPLE_ID)
    shutil.rmtree(sd, ignore_errors=True)
    os.makedirs(sd, exist_ok=True)
    _dump(sd, "cues.json", [{"t0": a, "t1": b, "orig": o, "zh": zh, "tr": {"zh": zh, "ja": ja}} for a, b, o, zh, ja in CUES])
    mz = _minutes("zh")
    _dump(sd, "minutes.json", mz)
    _dump(sd, "minutes.en.json", _minutes("en"))
    _dump(sd, "minutes.ja.json", _minutes("ja"))
    _dump(sd, "todos.json", [dict(a, done=False) for a in mz["action_items"]])
    core.update_meta(SAMPLE_ID, id=SAMPLE_ID, sample=True, started=datetime.datetime.now().isoformat(timespec="seconds"), title=_L["en"]["title"],
                     window_title="Zoom", duration=DURATION, status="done", has_video=False, lang="en", target_lang="zh-Hans", minutes_default="zh",
                     stages={n: {"state": "done", "pct": 1.0} for n in ("prep", "asr", "overview", "refine", "burn", "minutes", "archive")})


def ensure(force=False):
    """Seed the sample into a data folder that has no meetings yet (once ever); force=True brings it back after the user removed it."""
    if not force:
        if core.settings().get("sample_seeded"): return
        if any(core.read_meta(d) for d in os.listdir(core.DATA)):      # an existing user: don't clutter their list
            core.save_settings(sample_seeded=True); return
    create()
    core.save_settings(sample_seeded=True)


def remove():
    shutil.rmtree(core.sdir(SAMPLE_ID), ignore_errors=True)
    core.save_settings(sample_seeded=True)
