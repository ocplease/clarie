#Requires -Version 7.0
<#
Make the Windows installer and the in-app update files in dist-win\ (the counterpart of package.sh). Run on Windows (x64)
with PowerShell 7, uv, the .NET SDK and Inno Setup 6/7 (CI: .github/workflows/windows.yml).

  pwsh windows\package.ps1   →  dist-win\Clarie\                 the app as installed (Clarie.exe, app\, python\)
                                 dist-win\Clarie-Setup.exe         the installer people download
                                 dist-win\updates\Clarie-Setup-<build>.exe, Clarie-win-patch-<build>.zip, latest-windows.json

In-app updates (backend/updater.py) work as on the Mac: every build has a build number (commit count, or $env:BUILD) and a
"shell" id, a hash of everything a hot patch can't replace (the C# shell, the Python helpers, the package lists, the
Python version; not the installer or this script, see $ShellEpoch). Same shell as the user's build → the small patch (backend web config
version.json); otherwise the full installer, run silently.
  $env:UPDATE_BASE   where the files will be published (default https://clarie.card0.app/updates)
  $env:NOTES         release notes (default: last commit subject)
  $env:SIGN_PFX (base64 .pfx) + $env:SIGN_PFX_PASSWORD   Authenticode-sign Clarie.exe and the installer
#>
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $Repo

function Exec([scriptblock]$cmd) {
    & $cmd
    if ($LASTEXITCODE -ne 0) { throw "failed (exit $LASTEXITCODE): $cmd" }
}
function Step($msg) { Write-Host "· $msg" -ForegroundColor Cyan }

# must grow with every release; config/build-offset carries the count over from before the repository went open source
$OffsetFile = Join-Path $Repo "config\build-offset"
$Offset = if (Test-Path $OffsetFile) { [int]((Get-Content $OffsetFile -Raw).Trim()) } else { 0 }
$Build = if ($env:BUILD) { $env:BUILD } else { [string]($Offset + [int](git rev-list --count HEAD).Trim()) }
$Commit = (git describe --tags --always 2>$null) ?? (Get-Date -Format yyyyMMdd)
if (git status --porcelain 2>$null) { Write-Warning "uncommitted changes: build $Build will match the last commit's number (commit, or set BUILD)" }
$UpdateBase = if ($env:UPDATE_BASE) { $env:UPDATE_BASE } else { 'https://clarie.card0.app/updates' }
foreach ($f in 'windows\helpers\requirements.txt', 'backend\server.py', 'web\index.html') {
    if (-not (Test-Path $f)) { throw "missing $f" }
}

$D = Join-Path $Repo 'dist-win'; $A = Join-Path $D 'Clarie'; $U = Join-Path $D 'updates'
if (Test-Path $D) { Remove-Item -Recurse -Force $D }
New-Item -ItemType Directory -Force $A, "$A\app", $U | Out-Null

# ---------------------------------------------------------------- Python
Step 'Python 3.12 (python-build-standalone via uv)'
$uv = (Get-Command uv -ErrorAction SilentlyContinue)?.Source
if (-not $uv) { throw 'uv not found (https://docs.astral.sh/uv/)' }
Exec { & $uv python install 3.12 }
$SrcPy = (& $uv python find --managed-python 3.12).Trim()
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $SrcPy)) { throw 'uv-managed Python 3.12 not found' }
$PyHome = Split-Path $SrcPy
Write-Host "  $PyHome"
Copy-Item -Recurse $PyHome "$A\python"
# not needed at run time; tkinter and tcl\ stay (the overlay helper draws with Tk)
foreach ($x in 'Lib\test', 'Lib\idlelib', 'Lib\turtledemo', 'Lib\ensurepip', 'Lib\EXTERNALLY-MANAGED', 'include', 'libs', 'Scripts') {
    $p = Join-Path "$A\python" $x
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}
Get-ChildItem "$A\python\Lib\site-packages" -Force -ErrorAction SilentlyContinue | Where-Object Name -ne 'README.txt' | Remove-Item -Recurse -Force
Get-ChildItem "$A\python" -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
$Py = "$A\python\python.exe"
$PyVer = (& $Py -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()

# windows\requirements.lock pins every package (made from requirements.txt + helpers\requirements.txt; see its first line), so
# each build bundles the same versions
Step 'packages (windows\requirements.lock)'
Exec { & $uv pip install --python $Py --break-system-packages --link-mode copy --quiet -r windows\requirements.lock }
Exec { & $uv pip check --python $Py }
foreach ($x in 'Scripts', 'Lib\site-packages\bin') {       # console launchers point at this build machine's paths
    $p = Join-Path "$A\python" $x
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}
& $uv pip freeze --python $Py | Set-Content "$D\packages.txt"

# ---------------------------------------------------------------- app
Step 'backend, dashboard, helpers'
Copy-Item -Recurse backend "$A\app\backend"
Copy-Item -Recurse web "$A\app\web"
New-Item -ItemType Directory "$A\app\config" | Out-Null
Copy-Item config\cloud.json, config\glossary.example.txt, config\update-keys.txt "$A\app\config\"
Copy-Item -Recurse windows\helpers "$A\app\bin"
Get-ChildItem "$A\app" -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
Get-ChildItem "$A\app" -Recurse -File -Include *.pyc | Remove-Item -Force

Step 'app shell (Clarie.exe)'
$ShellOut = Join-Path $D 'shell-build'
Exec { dotnet build windows\shell\Clarie.csproj -c Release -o $ShellOut -p:Version=1.0.$Build --nologo -v quiet }
foreach ($f in 'Clarie.exe', 'Clarie.exe.config', 'Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll') { Copy-Item "$ShellOut\$f" $A }
New-Item -ItemType Directory -Force "$A\runtimes\win-x64\native" | Out-Null
Copy-Item "$ShellOut\runtimes\win-x64\native\WebView2Loader.dll" "$A\runtimes\win-x64\native\"

# ---------------------------------------------------------------- version
Step "version (build $Build)"
# what can only change with a full update. Line endings are normalized so every checkout hashes the same.
$shellFiles = @(Get-ChildItem windows\shell -File | Where-Object { $_.Extension -in '.cs', '.csproj', '.manifest', '.config', '.ico' }) +
              @(Get-ChildItem windows\helpers -File -Recurse | Where-Object { $_.Extension -in '.py', '.txt' -and $_.FullName -notmatch '__pycache__' }) +
              @(Get-Item windows\requirements.txt, windows\requirements.lock) +
              @(Get-Item config\update-keys.txt)     # read from the install only, never from a patch: a key change needs the full update
# Not installer.iss or this script: they decide how the files get there, not what runs, and a fix to either shouldn't turn
# the next release into a 150 MB update for everyone. If a change here alters what is bundled outside app\ (another native
# file, another Python), raise $ShellEpoch so installed copies take the full update.
$ShellEpoch = 1
$sha = [System.Security.Cryptography.SHA256]::Create()
$ms = [System.IO.MemoryStream]::new()
$byRel = @{}; foreach ($f in $shellFiles) { $byRel[[System.IO.Path]::GetRelativePath($Repo, $f.FullName).Replace('\', '/')] = $f }
$rels = [string[]]$byRel.Keys; [Array]::Sort($rels, [StringComparer]::Ordinal)      # same order on every machine
foreach ($rel in $rels) {
    $f = $byRel[$rel]
    $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
    if ($f.Extension -ne '.ico') { $bytes = [System.Text.Encoding]::UTF8.GetBytes([System.Text.Encoding]::UTF8.GetString($bytes).Replace("`r`n", "`n")) }
    $head = [System.Text.Encoding]::UTF8.GetBytes("$rel`n"); $ms.Write($head, 0, $head.Length); $ms.Write($bytes, 0, $bytes.Length)
}
$tail = [System.Text.Encoding]::UTF8.GetBytes("python $PyVer windows x64" + $(if ($ShellEpoch -ne 1) { " epoch $ShellEpoch" })); $ms.Write($tail, 0, $tail.Length)
$ShellHash = ([System.BitConverter]::ToString($sha.ComputeHash($ms.ToArray())) -replace '-', '').ToLower().Substring(0, 16)
# The shell that builds 112-157 went out with (its id still counted the installer and this script): the same shell keeps the id
# its users have, so they go on getting hot patches.
$ShellAlias = @{ 'd05d27cebcb6e642' = 'e3487895a335778d' }
if ($ShellAlias.ContainsKey($ShellHash)) { $ShellHash = $ShellAlias[$ShellHash] }
[ordered]@{ build = [int]$Build; version = '1.0'; shell = $ShellHash; commit = "$Commit"; platform = 'windows' } |
    ConvertTo-Json -Compress | Set-Content -Encoding utf8NoBOM "$A\app\version.json"
Write-Host "  shell $ShellHash"

# ---------------------------------------------------------------- smoke test
Step 'smoke test of the bundled Python'
$smoke = @'
import sys, os, importlib, importlib.metadata as md, re
import av, imageio_ffmpeg, numpy, truststore, faster_whisper, ctranslate2, tkinter
assert os.path.dirname(sys.executable).lower() == sys.prefix.lower() and sys.prefix.lower().endswith("python"), sys.prefix
assert "site-packages" in faster_whisper.__file__
tkinter.Tcl().eval("info patchlevel")          # Tcl's library is found (the overlay helper needs tcl\)
print("  ffmpeg:", os.path.basename(imageio_ffmpeg.get_ffmpeg_exe()), "| ctranslate2", ctranslate2.__version__)
# every package the helpers list must import (by its top-level modules)
req = os.path.join(sys.argv[1], "requirements.txt")
for line in open(req, encoding="utf-8") if os.path.exists(req) else []:
    name = re.split(r"[\s;<>=!~\[#]", line.strip(), maxsplit=1)[0]
    if not name or name.startswith("-"): continue
    dist = md.distribution(name)
    tops = (dist.read_text("top_level.txt") or "").split() or sorted({f.parts[0].removesuffix(".py") for f in dist.files or []
                                                                       if f.parts and not f.parts[0].endswith((".dist-info", ".data")) and f.suffix in (".py", "") })
    ok = []
    for t in tops:
        try: importlib.import_module(t); ok.append(t)
        except Exception as e: print("   ", name, t, "->", type(e).__name__, e)
    assert ok, f"helper dependency {name} does not import ({tops})"
    print("  helper dep", name, "->", ", ".join(ok[:4]))
print("  ok:", sys.version.split()[0])
'@
Set-Content -Encoding utf8NoBOM "$D\smoke.py" $smoke
Exec { & $Py -I -B "$D\smoke.py" "$A\app\bin" }        # isolated: no PYTHONPATH / user site, like the app
Remove-Item "$D\smoke.py"
& $Py -m compileall -q -j 0 "$A\python\Lib" "$A\app\backend" "$A\app\bin" | Out-Null      # the app runs with PYTHONDONTWRITEBYTECODE

# ---------------------------------------------------------------- signing
$signtool = $null; $pfx = $null
if ($env:SIGN_PFX -and $env:SIGN_PFX_PASSWORD) {
    $signtool = (Get-Command signtool -ErrorAction SilentlyContinue)?.Source ??
                (Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1)?.FullName
    if (-not $signtool) { throw 'SIGN_PFX is set but signtool.exe was not found (Windows SDK)' }
    $pfx = Join-Path ([System.IO.Path]::GetTempPath()) "clarie-$PID.pfx"
    [System.IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:SIGN_PFX))
} else { Write-Warning 'SIGN_PFX / SIGN_PFX_PASSWORD not set: Clarie.exe and the installer stay unsigned (SmartScreen will warn)' }
function Sign($file) {
    if (-not $signtool) { return }
    & $signtool sign /q /f $pfx /p $env:SIGN_PFX_PASSWORD /fd sha256 /tr http://timestamp.digicert.com /td sha256 $file | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "signing $file failed" }
    Write-Host "  signed $(Split-Path -Leaf $file)"
}

try {
    Sign "$A\Clarie.exe"

    # ------------------------------------------------------------ installer
    Step 'installer (Inno Setup)'
    $iscc = (Get-Command iscc -ErrorAction SilentlyContinue)?.Source ??
            (Get-ChildItem "${env:ProgramFiles(x86)}\Inno Setup *\ISCC.exe", "$env:ProgramFiles\Inno Setup *\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup *\ISCC.exe" -ErrorAction SilentlyContinue |
             Sort-Object FullName | Select-Object -Last 1)?.FullName
    if (-not $iscc) { throw 'ISCC.exe not found: install Inno Setup (choco install innosetup)' }
    $isccArgs = @('/Qp', "/DAppBuild=$Build", "/DAppFiles=$A", "/DOutDir=$D")
    # Simplified Chinese ships with Inno Setup 7; for 6.x take the (unofficial) translation of the last 6.x release
    if (-not (Test-Path (Join-Path (Split-Path $iscc) 'Languages\ChineseSimplified.isl'))) {
        try {
            Invoke-WebRequest -UseBasicParsing -OutFile "$D\ChineseSimplified.isl" `
                'https://raw.githubusercontent.com/jrsoftware/issrc/is-6_7_4/Files/Languages/Unofficial/ChineseSimplified.isl'
            $isccArgs += "/DZhIsl=$D\ChineseSimplified.isl"
        } catch { Write-Warning "Chinese installer translation not available, English only: $_" }
    }
    & $iscc @isccArgs windows\installer.iss
    if ($LASTEXITCODE -ne 0 -and ($isccArgs -match '^/DZhIsl=')) {
        Write-Warning 'ISCC failed with the downloaded Chinese translation; retrying in English only'
        & $iscc ($isccArgs | Where-Object { $_ -notmatch '^/DZhIsl=' }) windows\installer.iss
    }
    if ($LASTEXITCODE -ne 0) { throw "ISCC failed ($LASTEXITCODE)" }
    Sign "$D\Clarie-Setup.exe"
} finally {
    if ($pfx -and (Test-Path $pfx)) { Remove-Item -Force $pfx }
}

# ---------------------------------------------------------------- update files
Step 'in-app update files'
Copy-Item "$D\Clarie-Setup.exe" "$U\Clarie-Setup-$Build.exe"
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$patch = "$U\Clarie-win-patch-$Build.zip"       # not Clarie-patch-: the Mac release of the same commit has the same build number
$zip = [System.IO.Compression.ZipFile]::Open($patch, 'Create')
try {
    $root = "$A\app"
    $items = @(Get-ChildItem "$root\backend", "$root\web", "$root\config" -Recurse -File) + @(Get-Item "$root\version.json")
    foreach ($f in $items) {
        $rel = [System.IO.Path]::GetRelativePath($root, $f.FullName).Replace('\', '/')     # zip paths use forward slashes
        if ($rel -match '(^|/)__pycache__/' -or $rel.EndsWith('.pyc')) { continue }
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $f.FullName, $rel, 'Optimal') | Out-Null
    }
} finally { $zip.Dispose() }

function Item($name) {
    $p = Join-Path $U $name
    [ordered]@{ url = "$UpdateBase/$name"; sha256 = (Get-FileHash -Algorithm SHA256 $p).Hash.ToLower(); size = (Get-Item $p).Length }
}
$notes = if ($env:NOTES) { $env:NOTES } else { (git log -1 --format=%s 2>$null) }
$manifest = [ordered]@{
    build = [int]$Build; version = '1.0'; shell = $ShellHash; platform = 'windows'
    notes = if ($notes) { [ordered]@{ en = $notes; zh = $notes; ja = $notes } } else { @{} }
    patch = Item "Clarie-win-patch-$Build.zip"
    full = Item "Clarie-Setup-$Build.exe"
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8NoBOM "$U\latest-windows.json"

Remove-Item -Recurse -Force $ShellOut
Get-ChildItem "$D\Clarie-Setup.exe", "$U\*" | ForEach-Object { '{0,8:N1} MB  {1}' -f ($_.Length / 1MB), $_.Name }
Write-Host "Done: dist-win\Clarie-Setup.exe (build $Build, shell $ShellHash)" -ForegroundColor Green
