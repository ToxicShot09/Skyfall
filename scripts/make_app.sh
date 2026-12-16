#!/bin/bash
# Build Skyfall.app from the Swift package, without Xcode.
#
# macOS ties the Screen Recording and Accessibility grants to the app's code
# signature. An ad-hoc signature changes on every build, which would make macOS
# forget the grants each time, so this signs with a stable local identity when
# one exists. Create one once with scripts/make_signing_identity.sh, or pass
# SKYFALL_SIGN_IDENTITY="Your Identity Name".
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/dist/Skyfall.app"
IDENTITY="${SKYFALL_SIGN_IDENTITY:-Skyfall Local Signing}"

swift build -c release --package-path "$ROOT/host" --product Skyfall
BIN="$(swift build -c release --package-path "$ROOT/host" --show-bin-path)/Skyfall"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/Skyfall"
cp "$ROOT/assets/Skyfall.icns" "$ROOT/assets/MenuBarIcon.pdf" "$APP/Contents/Resources/"
# Where the app finds the Python engine. This build runs the engine from the repo.
printf '%s\n' "$ROOT/engine" > "$APP/Contents/Resources/engine-path"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>dev.skyfall.app</string>
    <key>CFBundleName</key><string>Skyfall</string>
    <key>CFBundleDisplayName</key><string>Skyfall</string>
    <key>CFBundleExecutable</key><string>Skyfall</string>
    <key>CFBundleIconFile</key><string>Skyfall</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.0.1</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>LSUIElement</key><true/>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSMicrophoneUsageDescription</key>
    <string>Skyfall listens for spoken commands. Audio is transcribed on this Mac and never leaves it.</string>
</dict>
</plist>
PLIST

if security find-identity -p codesigning 2>/dev/null | grep -q "\"$IDENTITY\""; then
    codesign --force --sign "$IDENTITY" --identifier dev.skyfall.app "$APP"
    echo "Signed with: $IDENTITY"
else
    codesign --force --sign - --identifier dev.skyfall.app "$APP"
    echo "Signed ad hoc. macOS will ask for Screen Recording and Accessibility again after each rebuild."
    echo "Run scripts/make_signing_identity.sh once to avoid that."
fi
echo "Built $APP"
