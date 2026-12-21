"""Live subtitles on Windows use SenseVoice once its model is there; Whisper stays for processing afterwards.

Run: python3 tests/test_live_asr.py   (or pytest). Recognition itself runs when MP_LIVE_ASR_MODEL names a SenseVoice folder."""
import importlib.util, os, sys, tempfile, types, wave
os.environ["MP_DATA"] = tempfile.mkdtemp()
os.environ["MP_MODEL_DIR"] = MODEL_DIR = tempfile.mkdtemp()
MODEL = os.environ.pop("MP_LIVE_ASR_MODEL", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import numpy as np
import core, model

# Everything these tests swap out, put back after each test (pytest calls setup_function / teardown_function),
# so later tests in the same run see the real platform: with IS_WIN left True, file locks on macOS/Linux reach for msvcrt.
# MODEL_ROOT is set again here because core may have been imported (by another test file) before MP_MODEL_DIR was set above:
# setup() would then write and delete the .complete marker in the developer's real model folder.
PATCHED = ((core, "IS_WIN"), (core, "LIVE_ASR_REPO"), (core, "MODEL_ROOT"), (core, "asr_model_path"), (core, "whisper_ok"),
           (importlib.util, "find_spec"))
_saved = {}


def setup_function(f=None):
    _saved.update(attrs=[(o, n, getattr(o, n)) for o, n in PATCHED], sv=dict(core._sv), env=os.environ.get("MP_LIVE_ASR"),
                  find_spec=importlib.util.find_spec)
    core.MODEL_ROOT = MODEL_DIR


def teardown_function(f=None):
    for o, n, v in _saved.pop("attrs", ()): setattr(o, n, v)
    core._sv.clear(); core._sv.update(_saved.pop("sv", {}))
    _saved.pop("find_spec", None); env = _saved.pop("env", None)
    if env is None: os.environ.pop("MP_LIVE_ASR", None)
    else: os.environ["MP_LIVE_ASR"] = env


def setup(win=True, pref="auto", sherpa=True, sv=False, whisper=False):
    core.IS_WIN = win
    os.environ["MP_LIVE_ASR"] = pref
    real = _saved["find_spec"]
    importlib.util.find_spec = lambda n, *a: (object() if sherpa else None) if n == "sherpa_onnx" else real(n, *a)
    d = core.sensevoice_dir(); os.makedirs(d, exist_ok=True)
    mark = os.path.join(d, ".complete")
    if sv: open(mark, "w").write("{}")
    elif os.path.exists(mark): os.remove(mark)
    core.asr_model_path = lambda: "/whisper" if whisper else None
    core.whisper_ok = lambda: True


def test_engine_choice():
    setup(sv=True); assert core.live_asr_engine() == "sensevoice" and core.live_local_fast()
    setup(sv=False); assert core.live_asr_engine() == "none"                     # Windows before any model: record only
    setup(sv=False, whisper=True); assert core.live_asr_engine() == "whisper" and not core.live_local_fast()
    setup(sv=True, pref="whisper", whisper=True); assert core.live_asr_engine() == "whisper"
    setup(sv=True, sherpa=False, whisper=True); assert core.live_asr_engine() == "whisper"   # hot patch onto an older install
    setup(win=False, sv=True); assert not core.sensevoice_wanted()                # Macs keep Whisper / the built-in recognizer
    setup(win=False, pref="sensevoice", sv=True); assert core.live_asr_engine() == "sensevoice"
    # processing afterwards is unchanged: still Whisper, and cloud is still preferred where Whisper is slow
    setup(sv=True, whisper=True); assert core.asr_engine() == "whisper" and not core.local_asr_fast()


def test_download_order():
    setup(sv=False, whisper=False)
    assert [t["repo"] for t in model.targets()] == [core.LIVE_ASR_REPO, core.ASR_REPO]     # the small live model first
    t = model.targets()[0]
    assert t["want"]("model.int8.onnx") and t["want"]("tokens.txt") and not t["want"]("model.onnx")   # not the 900 MB float model
    setup(win=False, sv=False); assert [t["repo"] for t in model.targets()] == [core.ASR_REPO]


def test_result_mapping():
    setup(sv=True)
    seen = {}

    class Rec:
        def __init__(self, lang, text, event="<|Speech|>"): self.lang, self.text, self.event = lang, text, event
        def create_stream(self):
            r = self
            class St:
                def accept_waveform(self, sr, a): seen["sr"] = sr
                result = types.SimpleNamespace(lang=r.lang, text=r.text, event=r.event)
            return St()
        def decode_stream(self, s): pass

    for raw, text, event, want in (("<|yue|>", "你好 。", "<|Speech|>", ("你好。", "zh")), ("<|en|>", "Hello.", "<|Speech|>", ("Hello.", "en")),
                                   ("<|ja|>", "うち の 中学 は Zoom で", "<|Speech|>", ("うちの中学は Zoom で", "ja")),
                                   ("<|nospeech|>", "", "<|Speech|>", ("", "")), ("<|ko|>", "안녕하세요", "<|Speech|>", ("안녕하세요", "ko")),
                                   # no speech: silence / noise, a tone, the first second of a line
                                   ("<|ko|>", "그.", "<|Speech|>", ("", "ko")), ("<|en|>", "Yeah.", "<|BGM|>", ("", "en")),
                                   ("<|en|>", ".", "<|Speech|>", ("", "en"))):
        core._sv.clear(); core._sv[(core.sensevoice_dir(), None)] = Rec(raw, text, event)
        assert core.sensevoice_transcribe(np.zeros(1600, np.float32), core.sensevoice_dir()) == want, raw
    assert seen["sr"] == 16000


def test_recognizes_speech():
    """Needs MP_LIVE_ASR_MODEL=<folder with model.int8.onnx, tokens.txt and en.wav (its test_wavs)> and sherpa-onnx."""
    if not MODEL or not os.path.exists(os.path.join(MODEL, "en.wav")): print("skipped: no MP_LIVE_ASR_MODEL"); return
    core.IS_WIN = True; core.LIVE_ASR_REPO = MODEL; core._sv.clear()
    w = wave.open(os.path.join(MODEL, "en.wav"))
    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    text, lang = core.sensevoice_transcribe(a, core.sensevoice_path())
    assert lang == "en" and "chieftain" in text.lower(), (lang, text)
    assert core.sensevoice_transcribe(np.zeros(16000, np.float32), core.sensevoice_path())[0] == ""
    assert core.sensevoice_transcribe((0.01 * np.random.randn(32000)).astype(np.float32), core.sensevoice_path())[0] == ""


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            setup_function(f)
            try: f()
            finally: teardown_function(f)
            print("ok", k)
