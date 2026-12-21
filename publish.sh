#!/bin/zsh
# Upload a release to the site's R2 bucket ($R2_BUCKET, default clarie-downloads), so that
#   - new users get it from the site (Clarie.dmg at /download; the Windows installer as Clarie-Setup.exe), and
#   - installed copies see the update in the sidebar (updates/latest.json, updates/latest-windows.json → hot patch or full app).
#
#   ./publish.sh            both: the Mac release made by ./package.sh (dist/) and the Windows release of the same commit. Nothing
#                           is uploaded unless both are ready, so Windows can't fall behind the Mac again (it once went two
#                           days without a release, and Windows users had to download the installer again to get anything).
#   ./publish.sh mac        the Mac release only
#   ./publish.sh windows    the Windows release only: dist-win/ if windows/package.ps1 ran here for this commit, else the build
#                           of this commit that CI (.github/workflows/windows.yml) staged in the bucket under ci/windows/<build>/
#                           (from the cloud, without a Mac: Actions → publish-windows → Run workflow, with the build number; it runs
#                           this on a Linux runner, .github/workflows/publish-windows.yml)
#
#   BUILD=…       the build to publish (default: this commit's number, config/build-offset + git rev-list --count HEAD, as package.sh uses). dist/ must
#                 be that build (else run ./package.sh again); a dist-win/ of another build is replaced by the CI build of BUILD.
#   WIN_RUN=<id>  publish the Windows build kept as an artifact of that GitHub Actions run (needs gh), whatever its build number.
#   NOTES="…"     release notes for Windows. Default: the Mac release notes of the same build (dist/ or the live latest.json).
#   FORCE=1       publish a build older than the live one (a rollback: new downloads get it, installed copies on a newer build
#                 stay there), or go on when the live manifest can't be read.
#   CHANNEL=beta  publish to the beta channel only: the update files and updates/latest-beta.json (latest-windows-beta.json),
#                 which only copies set to Settings → Update channel → Beta read. The download on the site (Clarie.dmg,
#                 Clarie-Setup.exe) and the stable manifests stay as they are. To promote a beta to everyone, publish the same
#                 build again without CHANNEL (same dist/, or the CI build of that commit, which R2 keeps 7 days).
#   RAISE_MIN_OS=1  publish a stable build whose min_os (the oldest macOS / Windows it runs on) is higher than the live one's.
#                 Copies from before min_os existed ignore it and would install a build that won't open on their system.
#
# Needs wrangler logged in (npx wrangler login, or CLOUDFLARE_API_TOKEN) and CLOUDFLARE_ACCOUNT_ID set to the account that
# holds the bucket (the site and its config live in the private clarie-cloud repository). Each manifest
# goes last, after its files are checked against it and uploaded, so the app never sees a release whose files aren't there yet.
# A failed upload is retried 4 times; if it still fails the script stops before the manifest, and running it again finishes.
set -e
cd "$(dirname "$0")"
BASE=${UPDATE_BASE:-https://clarie.card0.app/updates}
BUCKET=${R2_BUCKET:-clarie-downloads}
CHANNEL=${CHANNEL:-stable}
case "$CHANNEL" in stable|beta) ;; *) echo "CHANNEL must be stable or beta (got: $CHANNEL)"; exit 2 ;; esac
[ -n "$CLOUDFLARE_ACCOUNT_ID" ] || echo "! CLOUDFLARE_ACCOUNT_ID is not set: wrangler will ask which account (or fail in CI)"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT

put() {
  local i
  for i in 1 2 3 4 5; do
    npx wrangler r2 object put "$BUCKET/$1" --file "$2" --content-type "$3" --remote && return 0
    if [ $i -lt 5 ]; then echo "! upload of $1 failed (try $i of 5), again in $((i * 5))s"; sleep $((i * 5)); fi
  done
  echo "Upload of $1 failed 5 times. Its manifest was not uploaded, so the app doesn't see this release yet: run ./publish.sh again."
  exit 1
}

# mname <stable manifest name>: the manifest of $CHANNEL (latest.json → latest-beta.json on the beta channel)
mname() { if [ "$CHANNEL" = beta ]; then echo "${1%.json}-beta.json"; else echo "$1"; fi; }

build_of() { python3 -c 'import json, sys; print(int(json.load(open(sys.argv[1], encoding="utf-8-sig"))["build"]))' "$1"; }

# The build this commit gets: BUILD=… or the commit count (wrong in a shallow clone, so not then).
want_build() {
  [ -z "$BUILD" ] || { echo $BUILD; return; }
  [ "$(git rev-parse --is-shallow-repository)" = false ] || { echo "Shallow clone: the commit count isn't the build number. git fetch --unshallow, or set BUILD=…" >&2; exit 1; }
  echo $(( $(cat config/build-offset 2>/dev/null || echo 0) + $(git rev-list --count HEAD) ))
}

# fetch_live <manifest name>: the live manifest into $T/<name> (cache-busted). False if there is none yet (404). Stops if the
# site can't be read, unless FORCE=1.
fetch_live() {
  local code
  code=$(curl -sS -m 30 -o "$T/$1" -w '%{http_code}' "$BASE/$1?t=$(date +%s)") || true
  [ "$code" != 200 ] || return 0
  [ "$code" != 404 ] || return 1
  [ "$FORCE" = 1 ] && { echo "! can't read $BASE/$1 (HTTP ${code:-error}), going on (FORCE=1)" >&2; return 1; }
  echo "Can't read $BASE/$1 (HTTP ${code:-error}), so can't check this build isn't older than the live one (FORCE=1 goes on)."; exit 1
}

# r2_get <key> <file>: an object of the bucket into a local file. False (with wrangler's output) if it can't be fetched.
r2_get() {
  local out=${2:A} log=$T/r2.log
  npx wrangler r2 object get "$BUCKET/$1" --file "$out" --remote >$log 2>&1 && return 0
  tail -3 $log >&2; return 1
}

# fetch_staged <build>: the Windows build that CI staged under ci/windows/<build>/ into dist-win/, as windows/package.ps1 lays it out.
fetch_staged() {
  local D=dist-win P=ci/windows/$1
  echo "· Windows build $1 from R2 ($P/, staged by CI)"
  rm -rf $D; mkdir -p $D/updates
  r2_get $P/latest-windows.json $D/updates/latest-windows.json || {
    rm -rf $D
    echo "Windows build $1 isn't staged on R2 ($P/latest-windows.json). CI stages each build of main there once it passes, about"
    echo "20 min after the push (it needs the CLOUDFLARE_R2_TOKEN secret). WIN_RUN=<run id> takes a GitHub artifact instead."; exit 1; }
  r2_get $P/Clarie-win-patch-$1.zip $D/updates/Clarie-win-patch-$1.zip || { echo "Can't fetch $P/Clarie-win-patch-$1.zip."; exit 1; }
  r2_get $P/Clarie-Setup-$1.exe $D/updates/Clarie-Setup-$1.exe || { echo "Can't fetch $P/Clarie-Setup-$1.exe."; exit 1; }
  cp $D/updates/Clarie-Setup-$1.exe $D/Clarie-Setup.exe       # the installer people download is the same file
}

# not_older <manifest name> <build>: refuse a build older than the live one, unless FORCE=1.
not_older() {
  local live=0
  fetch_live $1 && live=$(build_of "$T/$1")
  if [ $2 -lt $live ]; then
    [ "$FORCE" = 1 ] || { echo "Build $2 is older than the live build $live ($BASE/$1). FORCE=1 publishes it anyway (a rollback)."; exit 1; }
    echo "! rolling back from build $live to $2 (FORCE=1)"
  elif [ $2 -eq $live ]; then
    echo "! build $2 is already live: uploading it again (copies already on build $2 won't get changed files)"
  fi
}

# channel_ok <stable manifest name> <manifest file>: on the beta channel, the build must be newer than the live stable one (beta
# copies take whichever is newer, so an older beta reaches no one). On stable: min_os may not go up unless RAISE_MIN_OS=1
# (builds from before min_os existed ignore it). $2's min_os is checked against the live manifest's, or the floor the builds
# had before min_os was written down (macOS 15.0, Windows 10.0).
channel_ok() {
  local live=0 floor=15.0
  [ "$1" = latest-windows.json ] && floor=10.0
  if [ "$CHANNEL" = beta ]; then
    fetch_live $1 && live=$(build_of "$T/$1")
    [ $(build_of $2) -gt $live ] || [ "$FORCE" = 1 ] || {
      echo "Build $(build_of $2) isn't newer than the live stable build $live: beta copies would stay on stable (FORCE=1 goes on)."; exit 1; }
    return 0
  fi
  fetch_live $1 || true
  python3 - "$2" "$T/$1" $floor <<'PY' || [ "$RAISE_MIN_OS" = 1 ] || exit 1
import json, re, sys
f, live, floor = sys.argv[1:]
v = lambda s: tuple(int(x) for x in re.findall(r"\d+", str(s or "")))
new = json.load(open(f, encoding="utf-8-sig")).get("min_os") or floor
try: old = json.load(open(live, encoding="utf-8-sig")).get("min_os") or floor
except (OSError, ValueError): old = floor
if v(new) > v(old):
    sys.exit(f"This build needs {new}, the live one {old}. Copies from before min_os existed would install it on an older system"
             f" and it wouldn't open. RAISE_MIN_OS=1 publishes it anyway (the site's request log shows which builds still check).")
PY
}

# verify <manifest> <patch name> <full name>: the manifest lists exactly these files (with {build} filled in), under /updates/, and
# both are here with its size and sha256. Prints the build number.
verify() {
  python3 - "$@" <<'PY'
import hashlib, json, os, sys
f, want = sys.argv[1], dict(patch=sys.argv[2], full=sys.argv[3])
m = json.load(open(f, encoding="utf-8-sig")); d = os.path.dirname(f)
for k in ("patch", "full"):
    it = m[k]; name = it["url"].rsplit("/", 1)[1]; p = os.path.join(d, name)
    if name != want[k].format(build=m["build"]) or "/updates/" not in it["url"]:
        sys.exit(f"{f}: {k} is {it['url']}, expected .../updates/{want[k].format(build=m['build'])} (package it again)")
    if not os.path.isfile(p): sys.exit(f"{p} is missing")
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""): h.update(b)
    if os.path.getsize(p) != it["size"] or h.hexdigest() != it["sha256"]: sys.exit(f"{p} does not match {f}")
print(m["build"])
PY
}

# win_notes <manifest> <build>: the Windows release notes are NOTES=…, else the Mac release notes of the same build (dist/ first,
# then the live latest.json, latest-beta.json on the beta channel). CI fills in the last commit subject, which is often just a merge title.
win_notes() {
  local src=
  if [ -n "$NOTES" ]; then src=env
  elif [ -f dist/updates/latest.json ] && [ "$(build_of dist/updates/latest.json)" = $2 ]; then src=dist/updates/latest.json
  elif fetch_live $(mname latest.json) && [ "$(build_of $T/$(mname latest.json))" = $2 ]; then src=$T/$(mname latest.json)
  fi
  [ -n "$src" ] || { echo "No Mac release of build $2 to take the notes from (dist/ or the live latest.json): set NOTES=\"…\"."; exit 1; }
  python3 - "$1" "$src" <<'PY'
import json, os, sys
f, src = sys.argv[1:]
m = json.load(open(f, encoding="utf-8-sig"))
if src == "env": n = os.environ["NOTES"]; notes = {"en": n, "zh": n, "ja": n}
else: notes = json.load(open(src, encoding="utf-8-sig")).get("notes") or {}
print(f"· notes ({'NOTES' if src == 'env' else 'Mac release'}): {notes.get('en') or '(none)'}")
if m.get("notes") != notes:
    m["notes"] = notes
    with open(f, "w", encoding="utf-8") as fh: json.dump(m, fh, indent=2, ensure_ascii=False); fh.write("\n")
PY
}

publish_mac() {
  local U=dist/updates WANT N
  [ -f $U/latest.json ] || { echo "No $U/latest.json — run ./package.sh first."; exit 1; }
  WANT=$(want_build); N=$(build_of $U/latest.json)
  [ "$N" = "$WANT" ] || { echo "dist/ is build $N, but this commit is build $WANT: run ./package.sh again (or BUILD=$N to publish it anyway)."; exit 1; }
  N=$(verify $U/latest.json 'Clarie-patch-{build}.zip' 'Clarie-{build}.zip')
  not_older $(mname latest.json) $N
  channel_ok latest.json $U/latest.json
  echo "· Mac build $N ($CHANNEL)"
  put updates/Clarie-patch-$N.zip $U/Clarie-patch-$N.zip application/zip
  put updates/Clarie-$N.zip $U/Clarie-$N.zip application/zip
  [ "$CHANNEL" = beta ] || put Clarie.dmg dist/Clarie.dmg application/x-apple-diskimage      # the site's download: stable only
  put updates/$(mname latest.json) $U/latest.json application/json
  echo "Published Mac build $N ($CHANNEL)."
}

publish_windows() {
  local D=dist-win M=dist-win/updates/latest-windows.json RUN=$WIN_RUN WANT N
  if [ -z "$RUN" ]; then
    WANT=$(want_build)
    if [ -f $M ] && [ "$(build_of $M)" != "$WANT" ]; then
      echo "· $D/ is build $(build_of $M), not this commit's build $WANT: removing it, fetching this commit's CI build"
      rm -rf $D
    fi
    if [ ! -f $M ]; then
      [ -z "$(git status --porcelain -- backend web config windows)" ] || echo "! uncommitted changes: publishing the CI build of the last commit"
      fetch_staged $WANT
    fi
  else
    echo "· Windows build from GitHub Actions run $RUN"
    rm -rf $D; mkdir -p $D
    gh run download $RUN --dir $D --pattern 'clarie-windows-*'
    local -a A; A=($D/clarie-windows-*(N/))       # one folder per artifact: move its content up to dist-win/
    [ ${#A} -eq 1 ] || { echo "Run $RUN gave ${#A} clarie-windows-* folders in $D, expected 1."; exit 1; }
    mv "$A[1]"/* $D/ && rmdir "$A[1]"
  fi
  [ -f $M ] || { echo "No $M — run windows/package.ps1 or let CI build it."; exit 1; }
  [ -f $D/Clarie-Setup.exe ] || { echo "No $D/Clarie-Setup.exe."; exit 1; }
  N=$(build_of $M)
  [ -n "$WIN_RUN" ] || [ "$N" = "$WANT" ] || { echo "$M is build $N, not build $WANT."; exit 1; }
  N=$(verify $M 'Clarie-win-patch-{build}.zip' 'Clarie-Setup-{build}.exe')
  not_older $(mname latest-windows.json) $N
  channel_ok latest-windows.json $M
  win_notes $M $N
  echo "· Windows build $N ($CHANNEL)"
  put updates/Clarie-win-patch-$N.zip $D/updates/Clarie-win-patch-$N.zip application/zip
  put updates/Clarie-Setup-$N.exe $D/updates/Clarie-Setup-$N.exe application/vnd.microsoft.portable-executable
  [ "$CHANNEL" = beta ] || put Clarie-Setup.exe $D/Clarie-Setup.exe application/vnd.microsoft.portable-executable
  put updates/$(mname latest-windows.json) $M application/json
  echo "Published Windows build $N ($CHANNEL)."
}

# both_ready: before a release of both, check each is there for this commit (dist/, and dist-win/ or a build CI staged on R2).
both_ready() {
  local WANT=$(want_build) M=dist-win/updates/latest-windows.json
  [ -f dist/updates/latest.json ] && [ "$(build_of dist/updates/latest.json)" = "$WANT" ] || {
    echo "The Mac release of build $WANT isn't in dist/: run ./package.sh first (or ./publish.sh windows for Windows only)."; exit 1; }
  [ -n "$WIN_RUN" ] && return 0
  [ -f $M ] && [ "$(build_of $M)" = "$WANT" ] && return 0
  r2_get ci/windows/$WANT/latest-windows.json $T/staged.json || {
    echo "Windows build $WANT isn't staged on R2 yet: push this commit and wait for the \"windows\" workflow (about 20 min), then"
    echo "run ./publish.sh again. Nothing was published. (./publish.sh mac publishes the Mac alone, leaving Windows behind.)"; exit 1; }
}

case "${1:-all}" in
  mac) publish_mac ;;
  windows|win) publish_windows ;;
  all) both_ready; publish_mac; publish_windows ;;
  *) echo "usage: ./publish.sh [all|mac|windows]"; exit 2 ;;
esac
