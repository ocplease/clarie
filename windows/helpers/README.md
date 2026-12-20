# Windows helpers

Python ports of the macOS helpers in `src/*.swift`, with the same command lines and stdin/stdout protocols. The backend runs them
as `[python.exe, <MP_BIN>/<name>.py, ...args]` (`core.helper`). Copy the whole folder: they share `_winutil.py`.
Extra packages: `requirements.txt`. Speech recognition has no helper here (`src/asr.swift`): Windows uses faster-whisper in the backend.

| helper | protocol |
|---|---|
| `capture.py --list-windows [--thumbs]` | JSON array on stdout: `{"id": HWND, "app", "bundle": "zoom.exe", "title", "w", "h", "thumb"?}`, pixel sizes |
| `capture.py --front <id>` | restores and focuses the window, exits |
| `capture.py --window <id> --record out.mp4 [--mic]` | s16le 16 kHz mono PCM on stdout (system audio, + mic with `--mic`); out.mp4 = H.264 of the window, audio track 0 system (AAC stereo), track 1 mic (AAC mono, `--mic` only). `--all` / no window: audio only |
| `overlay.py [--width f --bottom px --hide s --zh-size px --orig-size px]` | stdin JSON lines `{"lines":[{"orig","zh","fin"}]}`; exits on EOF |
| `detect.py` | stdout `{"ev":"mic",...}` on change, `{"ev":"click","action","tag"}`; stdin `{"cmd":"show",...}` / `{"cmd":"hide"}`; exits on EOF |
| `perms.py status\|request <kind>\|open <kind>` | last stdout line `{"mic","screen","speech","speech_needed"}` |

Stopping capture: write `stop\n` to its stdin, or close stdin (when stdin is a pipe EOF means stop), or Ctrl+C / Ctrl+Break.
It finalizes out.mp4 and exits 0 (a 25 s watchdog exits 1 if finishing hangs). It must be started with `stdin=subprocess.PIPE`:
an inherited stdin would be shared with the parent (and read by both). Exit code 2 = the window doesn't exist or can't be captured.
stderr lines start with `capture: ` (`started`, `recording WxH -> path`, `video via Windows.Graphics.Capture|PrintWindow`,
`window <app> - <title>`, `window closed`, `stopped`, errors).

## Trying them by hand (PowerShell, from this folder, with the bundled Python)

```powershell
python capture.py --list-windows | python -m json.tool          # add --thumbs: each window gets a data: URL
python capture.py --front 132456
# record a window until you type "stop" + Enter (or press Ctrl+C)
cmd /c "python capture.py --window 132456 --record %TEMP%\t.mp4 --mic > %TEMP%\t.pcm"    # cmd: PowerShell 5 mangles binary pipes
python -c "import av; c=av.open(r'$env:TEMP\t.mp4'); print([(s.type, s.codec_context.name) for s in c.streams], c.duration/1e6)"
# the PCM, as a wav: & (python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())") -f s16le -ar 16000 -ac 1 -i $env:TEMP\t.pcm $env:TEMP\t.wav

python overlay.py --hide 30     # then paste lines like this one (it exits when stdin closes: Ctrl+Z, Enter)
{"lines":[{"orig":"Hello everyone","zh":"大家好","fin":true},{"orig":"let us start","fin":false}]}

python detect.py          # start Zoom/Teams/Meet: a {"ev":"mic",...} line appears; then paste:
{"cmd":"show","tag":"start","title":"Zoom meeting detected","sub":"Record with Clarie","primary":"Start recording","secondary":"Not now","icon":"C:\\Program Files\\Zoom\\bin\\Zoom.exe"}

python perms.py status
```
