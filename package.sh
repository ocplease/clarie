#!/bin/zsh
# Make a self-contained Clarie.app + Clarie.dmg in dist/ for people to download (Apple silicon).
# Run ./build.sh first (the .venv and the app icon). Helpers are rebuilt here for macOS $MIN_MACOS+. Your dev Clarie.app is left alone.
#
#   ./package.sh            → dist/Clarie.app, dist/Clarie.dmg, plus the in-app update files (see below)
#   ./publish.sh            → uploads them, after which installed copies offer the update in the sidebar
#
# In-app updates (backend/updater.py): every build gets a build number (commit count, or BUILD=…) and a "shell" id — a hash
# of everything native (Swift app + helpers, Info.plist template, Python packages). If the shell is unchanged since the
# user's build, they get the small hot patch (backend/web/config); otherwise the whole new app.
#   dist/updates/Clarie-<build>.zip        the whole app (ditto zip)
#   dist/updates/Clarie-patch-<build>.zip  backend/ web/ config/ version.json
#   dist/updates/latest.json               manifest the app polls (upload it last). NOTES="…" sets the release notes.
#
# The app carries its own Python (the standalone build the .venv was made from) plus the .venv's package versions,
# minus PyTorch & friends: mlx-whisper only needs torch to convert models, never to transcribe.
set -e
cd "$(dirname "$0")"
[ "$(uname -m)" = "arm64" ] || { echo "Package on an Apple silicon Mac (the bundled Python and MLX are arm64)."; exit 1; }
for f in .venv/bin/python Clarie.app/Contents/Resources; do
  [ -e "$f" ] || { echo "Missing $f — run ./build.sh first."; exit 1; }
done

MIN_MACOS=15.0   # capture.swift records the microphone with ScreenCaptureKit, which needs macOS 15
VERSION=$(git describe --tags --always 2>/dev/null || date +%Y%m%d)
# must grow with every release: the app updates to a larger build. config/build-offset carries the count over from the history
# before the repository went open source (fresh history started at 1; the last build before it was 193).
BUILD=${BUILD:-$(( $(cat config/build-offset 2>/dev/null || echo 0) + $(git rev-list --count HEAD 2>/dev/null || echo 0) ))}
[ -z "$(git status --porcelain 2>/dev/null)" ] || echo "! uncommitted changes: build $BUILD will match the last commit's number (commit, or set BUILD=…)"
UPDATE_BASE=${UPDATE_BASE:-https://clarie.card0.app/updates}
PYHOME=$(.venv/bin/python -c 'import sys; print(sys.base_prefix)')
PYVER=$(.venv/bin/python -c 'import sys; print(f"python{sys.version_info[0]}.{sys.version_info[1]}")')
SITE=.venv/lib/$PYVER/site-packages

D=dist; A=$D/Clarie.app; R=$A/Contents/Resources
rm -rf $D; mkdir -p $A/Contents/MacOS $R/app

echo "· app shell and helpers (built for macOS $MIN_MACOS+, not just this Mac's version)"
TGT=arm64-apple-macos$MIN_MACOS
HELPER_PLIST=(-Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker src/helpers-Info.plist)
mkdir -p $R/app/bin
swiftc -O -target $TGT -o $A/Contents/MacOS/Clarie app/main.swift
swiftc -O -target $TGT -o $R/app/bin/capture src/capture.swift
swiftc -O -target $TGT -o $R/app/bin/overlay src/overlay.swift
swiftc -O -swift-version 5 -target $TGT -o $R/app/bin/asr src/asr.swift "${HELPER_PLIST[@]}"
swiftc -O -swift-version 5 -target $TGT -o $R/app/bin/perms src/perms.swift "${HELPER_PLIST[@]}"
swiftc -O -swift-version 5 -target $TGT -o $R/app/bin/detect src/detect.swift "${HELPER_PLIST[@]}"
cp Clarie.app/Contents/Info.plist $A/Contents/Info.plist
cp -R Clarie.app/Contents/Resources/. $R/
plutil -replace CFBundleShortVersionString -string "1.0" $A/Contents/Info.plist
plutil -replace CFBundleVersion -string "$BUILD" $A/Contents/Info.plist
plutil -replace LSMinimumSystemVersion -string "$MIN_MACOS" $A/Contents/Info.plist

echo "· backend, helpers, dashboard"
rsync -a --exclude __pycache__ backend $R/app/
rsync -a web $R/app/
mkdir -p $R/app/config && cp config/cloud.json config/glossary.example.txt config/update-keys.txt $R/app/config/

echo "· Python ($PYHOME)"
rsync -a \
  --exclude "lib/$PYVER/test" --exclude "lib/$PYVER/idlelib" --exclude "lib/$PYVER/tkinter" --exclude "lib/$PYVER/turtledemo" \
  --exclude "lib/$PYVER/ensurepip" --exclude "lib/$PYVER/site-packages" --exclude "lib/tcl*" --exclude "lib/tk*" --exclude "lib/itcl*" \
  --exclude "lib/$PYVER/EXTERNALLY-MANAGED" --exclude include --exclude share --exclude __pycache__ \
  "$PYHOME/" $R/python/
echo "· packages (the .venv's exact versions, minus torch; builds that run on macOS $MIN_MACOS+)"
# not copied from .venv: uv there picks wheels for *this* Mac's macOS (e.g. 26-only builds of mlx-metal and av)
UV=$(command -v uv || echo "$HOME/.uv-venv/bin/uv"); [ -x "$UV" ] || { echo "uv not found"; exit 1; }
REQ=$D/requirements.txt
for d in $SITE/*.dist-info; do
  n=$(sed -n 's/^Name: //p' $d/METADATA | head -1); v=$(sed -n 's/^Version: //p' $d/METADATA | head -1)
  case "$(echo $n | tr 'A-Z_' 'a-z-')" in torch|sympy|mpmath|networkx|setuptools|pip|jinja2|markupsafe) continue;; esac
  echo "$n==$v" | tr -d '\r'
done > $REQ
MACOSX_DEPLOYMENT_TARGET=$MIN_MACOS "$UV" pip install --native-tls --quiet --no-deps --only-binary :all: \
  --python-platform aarch64-apple-darwin --python-version ${PYVER#python} \
  --target $R/python/lib/$PYVER/site-packages -r $REQ
rm -rf $R/python/lib/$PYVER/site-packages/bin
NEWEST=$(grep -ho "macosx_[0-9]*_[0-9]*" $R/python/lib/$PYVER/site-packages/*.dist-info/WHEEL | sort -t_ -k2 -n | tail -1)
echo "  newest wheel needs: $NEWEST"
[ "${NEWEST#macosx_}" != "${NEWEST}" ] && [ "$(echo ${NEWEST#macosx_} | cut -d_ -f1)" -le "${MIN_MACOS%%.*}" ] || { echo "a package needs a newer macOS than $MIN_MACOS"; exit 1; }
find $R/python/lib/$PYVER/site-packages -type d -name tests -path "*/numpy/*" -prune -exec rm -rf {} + 2>/dev/null || true
find $R/python/lib/$PYVER/site-packages/scipy -type d -name tests -prune -exec rm -rf {} + 2>/dev/null || true

echo "· version (build $BUILD)"
# what can only change with a full app update; anything else ships as a hot patch. config/update-keys.txt too: the app reads
# the update keys from its bundle only (never from a patch), so a key change must reach installed copies as a full update.
SHELL_ID=$(cat app/main.swift src/capture.swift src/overlay.swift src/asr.swift src/perms.swift src/detect.swift src/helpers-Info.plist build.sh src/AppIcon.png $REQ config/update-keys.txt \
           <(echo "$PYVER $MIN_MACOS") | shasum -a 256 | cut -c1-16)
printf '{"build": %s, "version": "1.0", "shell": "%s", "commit": "%s"}\n' "$BUILD" "$SHELL_ID" "$VERSION" > $R/app/version.json
echo "  shell $SHELL_ID"

echo "· smoke test of the bundled Python"
env -i HOME=$HOME PATH=/usr/bin:/bin PYTHONNOUSERSITE=1 $R/python/bin/python3 -c '
import sys, av, imageio_ffmpeg, numpy, truststore, mlx_whisper, mlx.core, scipy.signal, numba
assert "site-packages" in mlx_whisper.__file__ and sys.prefix.endswith("python"), sys.prefix
print("  ok:", sys.version.split()[0], "| mlx_whisper", mlx_whisper.__file__.split("site-packages/")[1])'
$R/python/bin/python3 -m compileall -q -j 0 $R/python/lib $R/app/backend >/dev/null || true

# Signing identity. macOS remembers privacy permissions (screen recording, microphone, speech) by the app's designated
# requirement. Ad-hoc signing makes that the hash of each build, so every full update asked for the permissions again;
# signed with the same certificate it is "local.meetingpilot + this certificate" and the permissions carry over.
# The official builds use a self-signed certificate in the maintainer's login keychain; without it (forks, contributors) the
# app is signed ad hoc, which works the same apart from the permissions prompt after each full update. SIGN_ID picks another.
SIGN_ID=${SIGN_ID:-"Clarie Self-Signed Code Signing"}
if security find-identity -p codesigning 2>/dev/null | grep -q "\"$SIGN_ID\""; then
  echo "· sign ($SIGN_ID)"; SIGN=$SIGN_ID
else
  echo "! signing certificate \"$SIGN_ID\" not in the keychain: signing ad hoc (installed copies will ask for permissions again)"
  echo "  (to sign: import your certificate with  security import <your .p12> -T /usr/bin/codesign  and set SIGN_ID)"
  SIGN=-
fi
xattr -cr $A
# helpers and the bundled Python live under Resources, which --deep doesn't reach: sign them first, then the app (whose
# signature covers them)
for f in $R/app/bin/* $R/python/bin/python3*; do
  [ -f "$f" ] && [ ! -L "$f" ] && codesign --force -s "$SIGN" "$f"
done
codesign --force --deep -s "$SIGN" $A
codesign --verify --deep $A

echo "· dmg (styled window: background, icon layout, Clarie disk icon)"
B=$(mktemp -d)
swift src/dmg-background.swift $B/bg.png 1 >/dev/null
swift src/dmg-background.swift $B/bg@2x.png 2 >/dev/null
tiffutil -cathidpicheck $B/bg.png $B/bg@2x.png -out $B/bg.tiff >/dev/null 2>&1
UVX=$(command -v uvx || echo "$HOME/.uv-venv/bin/uvx")
"$UVX" --native-tls --quiet dmgbuild -s src/dmg-settings.py \
  -D app=$A -D background=$B/bg.tiff -D icon=$R/AppIcon.icns "Clarie" $D/Clarie.dmg
rm -rf $B

echo "· in-app update files"
U=$D/updates; mkdir -p $U
ditto -c -k --sequesterRsrc --keepParent $A $U/Clarie-$BUILD.zip
(cd $R/app && zip -qrX "$OLDPWD/$U/Clarie-patch-$BUILD.zip" backend web config version.json -x '*/__pycache__/*' '*.pyc')
# default notes: the last commit's subject; for a GitHub merge, the pull request's title (its body), never "Merge pull request
# #N from <owner>/<branch>", which users would see on the update button
if [ -z "$NOTES" ]; then
  NOTES=$(git log -1 --format=%s 2>/dev/null)
  case "$NOTES" in "Merge pull request "*|"Merge branch "*) NOTES=$(git log -1 --format=%b 2>/dev/null | sed -n '/./{p;q;}');; esac
fi
"$R/python/bin/python3" - "$U" "$BUILD" "$SHELL_ID" "$UPDATE_BASE" "$NOTES" <<'PY'
import sys, json, hashlib, os
u, build, shell, base, notes = sys.argv[1:]
def item(name):
    p = os.path.join(u, name); h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return {"url": f"{base}/{name}", "sha256": h.hexdigest(), "size": os.path.getsize(p)}
m = {"build": int(build), "version": "1.0", "shell": shell, "notes": {"en": notes, "zh": notes, "ja": notes} if notes else {},
     "patch": item(f"Clarie-patch-{build}.zip"), "full": item(f"Clarie-{build}.zip")}
json.dump(m, open(os.path.join(u, "latest.json"), "w"), indent=2, ensure_ascii=False)
PY
du -sh $A $D/Clarie.dmg $U/*.zip
echo "Done: $D/Clarie.dmg (build $BUILD). Publish the dmg and the update with ./publish.sh"
