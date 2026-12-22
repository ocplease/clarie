"""Live subtitle translation: seconds to the first word and to the whole reply, per line, for 20 meeting lines in Chinese,
English and Japanese, each asked the way sentences.Translator asks (the line plus up to 3 earlier ones with their subtitles).

    MP_DATA=$(mktemp -d) python3 tests/bench_live_translate.py api            # Clarie's model / your own endpoint (MP_LLM_*)
    MP_DATA=$(mktemp -d) python3 tests/bench_live_translate.py once:codex     # the agent started for every line (localagent.complete)
    MP_DATA=$(mktemp -d) python3 tests/bench_live_translate.py live:claude-code   # kept running (liveagent.py)

The agents run with the user's own sign-in (HOME stays as it is); MP_DATA must be a throwaway folder."""
import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
if not os.environ.get("MP_DATA"): sys.exit("set MP_DATA to a temporary folder first")
import core, sentences

LINES = [
    "Okay, let's get started, can everyone hear me?", "我们先过一下上周的进度。", "The API migration is about eighty percent done.",
    "但是移动端那边还有几个兼容性问题没解决。", "先週のリリースで、ログイン画面に不具合がありました。", "We rolled back the change on Tuesday night.",
    "所以这周五之前能不能把修复版本发出去？", "I think that's doable if QA signs off by Thursday.", "QAチームは木曜日までにテストを終わらせます。",
    "Another thing, the latency on the dashboard is still too high.", "我看了一下监控，主要是数据库查询太慢。",
    "Can we add a cache in front of the reporting service?", "キャッシュを入れると、データの鮮度が問題になります。",
    "Five minutes of staleness should be fine for reports.", "好，那就这么定，缓存五分钟。", "Who's going to own the contract review with the vendor?",
    "法務部に確認してから、来週返事します。", "Let's also loop in finance before we sign anything.", "下次会议我们重点讨论预算的问题。",
    "Thanks everyone, see you next week."]
SYSTEM = sentences.window_prompt("Simplified Chinese")


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p; f = int(k); c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def run(call, label, gap=float(os.environ.get("GAP", "0.3"))):
    shown, first, whole, failed = {}, [], [], 0
    for i, line in enumerate(LINES):
        ctx = range(max(0, i - 3), i)
        user = "\n".join([f"{j}: {LINES[k]}\n   shown: {shown.get(k) or '(none)'}" for j, k in enumerate(ctx, 1)] + [f"{len(ctx) + 1} (NEW): {line}"])
        t0, t1 = time.time(), [None]
        def on_delta(piece):
            if piece and t1[0] is None: t1[0] = time.time() - t0
        try: out = call(SYSTEM, user, on_delta)
        except Exception as e: print(f"{i:2d} failed: {str(e)[:200]}"); failed += 1; continue
        t = time.time() - t0
        z = sentences.parse_window(out).get(len(ctx) + 1); shown[i] = z; failed += not z
        first.append(t1[0] if t1[0] is not None else t); whole.append(t)
        print(f"{i:2d} first {first[-1]:.2f}s  whole {t:.2f}s  {z!r}", flush=True)
        time.sleep(gap)
    if first:
        print(json.dumps({"label": label, "lines": len(first), "failed": failed, "first_p50": round(pct(first, .5), 2), "first_p95": round(pct(first, .95), 2),
                          "whole_p50": round(pct(whole, .5), 2), "whole_p95": round(pct(whole, .95), 2)}))


if __name__ == "__main__":
    how = sys.argv[1] if len(sys.argv) > 1 else "api"
    if how == "api":
        run(lambda s, u, d: core.llm(s, u, model=core.LIVE_MODEL, max_tokens=600, retries=1, on_delta=d, builtin=True), f"api ({core.llm_mode()})")
    elif how.startswith("once:"):
        import localagent
        run(lambda s, u, d: localagent.complete(how[5:], s, u, d), how)
    elif how.startswith("live:"):
        import liveagent
        eid, t = how[5:], time.time()
        liveagent.warm(eid, SYSTEM)
        while not liveagent.ready(eid) and time.time() - t < 90: time.sleep(0.05)
        print(f"warmed up in {time.time() - t:.1f}s")
        run(lambda s, u, d: liveagent.translate(eid, s, u, d, patient=True), how)
        liveagent.close()
    else: sys.exit(__doc__)
