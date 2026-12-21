"""Live subtitles on this computer: how long each recognizer takes per line, with Clarie's own code (core.py) and settings.

    python3 tests/bench_live_asr.py meeting.mp4 [more files...] [--engines sensevoice,whisper] [--lang zh] [--line 4]

Each file is cut into lines of at most --line seconds (live.py cuts at pauses, at most 4-5 s), and each line is recognized the
way live.py does it: SenseVoice in one pass; Whisper with a language check first (skipped with --lang), as on Windows today.
Lines are cut at fixed times here, often inside a word, so read the text for a rough idea only: the timing is the point.
A recognizer keeps up with speech when a line takes well under its own length ("x real time" < 1; live.py also previews
in-progress lines, so it needs headroom).

Models: SenseVoice from MP_LIVE_ASR_MODEL (a folder with model.int8.onnx + tokens.txt) or the one Clarie downloaded;
Whisper from MP_ASR_MODEL or Clarie's download. Off Windows set MP_LIVE_ASR=sensevoice to use SenseVoice."""
import argparse, os, statistics, sys, time
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
os.environ.setdefault("MP_LIVE_ASR", "sensevoice")
import core

core.IS_WIN = core.IS_WIN or sys.platform != "darwin"      # Whisper the Windows way (faster-whisper on the CPU) off macOS too
SR = 16000


def load(path):
    import av
    c = av.open(path); rs = av.AudioResampler(format="s16", layout="mono", rate=SR); out = []
    for fr in c.decode(c.streams.audio[0]):
        for f in rs.resample(fr): out.append(f.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.float32) / 32768.0


def lines(audio, max_s):
    n = int(max_s * SR)
    return [audio[i:i + n] for i in range(0, len(audio), n) if len(audio[i:i + n]) >= SR // 2]


def run(engine, clip, lang):
    if engine == "sensevoice": return core.sensevoice_transcribe(clip, core.sensevoice_path(), lang)
    if not lang:
        p = core.whisper_lang_probs(clip, core.asr_model())
        lang = max(p, key=p.get) if p else None
    r = core.whisper_transcribe(clip, core.asr_model(), language=lang)
    return core.whisper_text(r), r.get("language") or lang or ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--engines", default="sensevoice,whisper")
    ap.add_argument("--lang", default=None, help="the meeting's language, as when it is chosen before recording")
    ap.add_argument("--line", type=float, default=4.0, help="longest line in seconds")
    a = ap.parse_args()
    clips = [(os.path.basename(f), c) for f in a.files for c in lines(load(f), a.line)]
    print(f"{len(clips)} lines, {sum(len(c) for _, c in clips) / SR:.1f} s of audio, {os.cpu_count()} CPUs\n")
    for engine in a.engines.split(","):
        if engine == "sensevoice" and not core.sensevoice_path(): print("sensevoice: no model (set MP_LIVE_ASR_MODEL)\n"); continue
        t = time.time(); run(engine, np.zeros(SR, dtype=np.float32), a.lang); load_s = time.time() - t
        took = []
        for name, clip in clips:
            t = time.time(); text, lang = run(engine, clip, a.lang); dt = time.time() - t
            took.append((dt, len(clip) / SR))
            print(f"  {engine:10} {name:14} {len(clip) / SR:4.1f} s -> {dt * 1000:6.0f} ms  [{lang}] {text}")
        ratio = sorted(d / s for d, s in took)
        print(f"{engine}: load {load_s:.1f} s; per line median {statistics.median(d for d, _ in took) * 1000:.0f} ms, "
              f"x real time median {statistics.median(ratio):.2f}, worst {ratio[-1]:.2f}\n")


if __name__ == "__main__":
    main()
