#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

OUT_APP="${1:-FlowLens.app}"
APP_CONTENTS="$OUT_APP/Contents"
mkdir -p "$APP_CONTENTS/MacOS" "$APP_CONTENTS/Resources"
cp monitor.py index.html "$APP_CONTENTS/Resources/"

cat > "$APP_CONTENTS/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleName</key><string>FlowLens</string>
<key>CFBundleDisplayName</key><string>流迹 FlowLens</string>
<key>CFBundleIdentifier</key><string>io.github.deltar-3k.flowlens</string>
<key>CFBundleExecutable</key><string>FlowLens</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleIconFile</key><string>FlowLens.icns</string>
<key>CFBundleShortVersionString</key><string>2.3.1</string>
<key>CFBundleVersion</key><string>6</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
EOF

if [ ! -f FlowLens.icns ] && [ -f icon.swift ]; then
    mkdir -p FlowLens.iconset
    swift icon.swift
    iconutil -c icns FlowLens.iconset -o FlowLens.icns
    rm -rf FlowLens.iconset
fi
if [ -f FlowLens.icns ]; then
    cp FlowLens.icns "$APP_CONTENTS/Resources/"
fi

swiftc -swift-version 5 Main.swift -framework WebKit -framework AppKit -o "$APP_CONTENTS/MacOS/FlowLens"
codesign --force --sign - "$OUT_APP"
echo "Built $OUT_APP"
