# Contributing to Clarie

Thanks for helping! Bug reports, fixes, translations and features are all welcome.

## Getting set up

### macOS (Apple silicon or Intel, macOS 14+ to build, 15+ to package)

1. Install the Xcode Command Line Tools (`xcode-select --install`) and [uv](https://docs.astral.sh/uv/).
2. `./build.sh` creates `.venv`, compiles the Swift helpers into `bin/` and builds a development `Clarie.app`.
3. Open `Clarie.app`. Grant **Screen & System Audio Recording** (and **Microphone** if you use it) when asked.

Rebuilding changes the ad-hoc signature, so macOS asks for the permissions again. Only rebuild when you change Swift code;
backend (`backend/`) and dashboard (`web/`) changes just need the app restarted.

### Windows 10/11

Install PowerShell 7, uv, the .NET SDK and Inno Setup 6, then run `./windows/package.ps1`. The native parts are in `windows/`
(see `windows/helpers/README.md`). The backend and dashboard are shared with macOS.

### An AI model for development

Either sign in to Clarie cloud from the app, or bring your own model so nothing is charged:

```bash
export MP_LLM_API_KEY=...  MP_LLM_BASE_URL=...  MP_LLM_MODEL=...   # any OpenAI-compatible endpoint
# or: export ANTHROPIC_API_KEY=...
./Clarie.app/Contents/MacOS/Clarie
```

`docs/development.md` lists every environment variable (`MP_DATA` for a separate data folder, `MP_ASR`, and more).

## Project layout

| Path | What it is |
|---|---|
| `backend/` | Python backend: capture → recognition → translation (`live.py`), post-processing (`post.py`), local API (`server.py`), MCP server, to-dos, notes, chat |
| `web/` | The dashboard (a single `index.html`), shown in the app's web view |
| `app/`, `src/` | macOS app shell and native helpers (Swift): capture, overlay, speech recognition, meeting detection, permissions |
| `windows/` | Windows shell (C#/WebView2), Python helpers and installer |
| `config/` | Client configuration (`cloud.json`) and the glossary example |
| `tests/` | Tests (plain Python scripts) |
| `docs/` | Developer notes and README assets |

## Running the tests

The tests are plain scripts. Run them with the project's virtualenv and a throwaway data folder:

```bash
for t in tests/test_*.py; do MP_DATA=$(mktemp -d) .venv/bin/python "$t" || echo "FAILED: $t"; done
```

Lint with `ruff check backend tests windows/helpers` (pyflakes only, see `ruff.toml`).

On every pull request, `.github/workflows/tests.yml` runs the tests on Linux and macOS, the lint, a JavaScript syntax check of the dashboard and a build of the macOS shell and helpers; the Windows workflow (`.github/workflows/windows.yml`) packages the app and smoke-tests it.

## Pull requests

- Keep each PR focused on one change, and say what it changes for the user and how you checked it.
- Match the surrounding style: the code favours short, direct functions and comments that explain *why*.
- User-facing text is in three languages (English, 中文, 日本語). Add new dashboard strings to every `I18N` table in
  `web/index.html`.
- Don't commit secrets, recordings or personal data. `.gitignore` already excludes `.env`, `sessions/`, `*.mp4` and `*.wav`.
- Never put a model provider's name, URL or model ID into code paths for Clarie cloud: the cloud chooses its models server-side.
  Bring-your-own-key settings belong in `MP_LLM_*` environment variables.

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
