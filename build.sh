#!/bin/zsh
# Build the native pieces (run once after cloning). Requires Xcode command line tools and uv.
set -e
cd "$(dirname "$0")"
# requirements-mac.lock pins every package (mlx-whisper, local Whisper, only on Apple silicon; other Macs use the macOS
# built-in recognizer, bin/asr); package.sh bundles what is in .venv, so builds carry the same versions
[ -d .venv ] || uv venv --python 3.12 .venv
uv pip install --native-tls --python .venv/bin/python -r requirements-mac.lock
mkdir -p bin
swiftc -O -o bin/capture src/capture.swift
swiftc -O -o bin/overlay src/overlay.swift
# helpers that talk to macOS privacy-protected APIs carry their own usage descriptions
HELPER_PLIST=(-Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker src/helpers-Info.plist)
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos14" -o bin/asr src/asr.swift "${HELPER_PLIST[@]}"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos14" -o bin/perms src/perms.swift "${HELPER_PLIST[@]}"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos14" -o bin/detect src/detect.swift "${HELPER_PLIST[@]}"   # meeting detection, calendar reminders, the bar
A=Clarie.app; rm -rf $A; mkdir -p $A/Contents/MacOS $A/Contents/Resources
swiftc -O -o $A/Contents/MacOS/Clarie app/main.swift
# app icon: the Icon Composer file src/AppIcon.icon (Liquid Glass on macOS 26, AppIcon.icns for older systems);
# without Xcode's actool, fall back to an .icns made from src/AppIcon.png
if ! xcrun actool src/AppIcon.icon --compile $A/Contents/Resources --app-icon AppIcon --platform macosx --target-device mac \
     --minimum-deployment-target 14.0 --output-partial-info-plist $(mktemp -d)/icon.plist >/dev/null 2>&1; then
  IS=$(mktemp -d)/AppIcon.iconset; mkdir -p $IS
  for s in 16 32 128 256 512; do sips -z $s $s src/AppIcon.png --out $IS/icon_${s}x${s}.png >/dev/null; sips -z $((s*2)) $((s*2)) src/AppIcon.png --out $IS/icon_${s}x${s}@2x.png >/dev/null; done
  iconutil -c icns $IS -o $A/Contents/Resources/AppIcon.icns
fi
cat > $A/Contents/Info.plist <<'PL'
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Clarie</string><key>CFBundleIconFile</key><string>AppIcon</string><key>CFBundleIconName</key><string>AppIcon</string><key>CFBundleIdentifier</key><string>local.meetingpilot</string>
<key>CFBundleName</key><string>Clarie</string><key>CFBundleDisplayName</key><string>Clarie</string>
<key>CFBundlePackageType</key><string>APPL</string><key>CFBundleVersion</key><string>1</string><key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSMinimumSystemVersion</key><string>14.0</string><key>NSHighResolutionCapable</key><true/>
<key>NSMicrophoneUsageDescription</key><string>用于把你的声音识别成字幕并录进会议视频</string>
<key>NSCalendarsFullAccessUsageDescription</key><string>读取日历里即将开始的会议,在会前提醒你,并用日程标题命名录制</string><key>NSCalendarsUsageDescription</key><string>读取日历里即将开始的会议,在会前提醒你,并用日程标题命名录制</string>
<key>NSSpeechRecognitionUsageDescription</key><string>在无法运行 Whisper 模型的 Mac 上,使用 macOS 语音识别把会议音频转成字幕</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PL
codesign --force --deep -s - $A
echo "Built. Open Clarie.app (re-building changes the signature: re-grant Screen Recording permission)."
