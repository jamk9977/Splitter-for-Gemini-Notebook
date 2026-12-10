#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="Splitter for Gemini Notebook"
APP_BUNDLE="$DIR/$APP_NAME.app"
CONTENTS_DIR="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RES_DIR="$CONTENTS_DIR/Resources"
RES_APP_DIR="$RES_DIR/app"
MODULE_CACHE="/tmp/swift-module-cache"

mkdir -p "$DIR/bin" "$MODULE_CACHE"

echo "1/4 Compiling pdf_splitter and media_splitter..."
# Universal binary (Apple Silicon + Intel) helper
build_universal() {
  local out="$1"; shift
  local tmp; tmp="$(mktemp -d)"
  for arch in arm64 x86_64; do
    swiftc -O -swift-version 5 -target "$arch-apple-macosx12.0" \
      -module-cache-path "$MODULE_CACHE" "$@" -o "$tmp/$arch"
  done
  lipo -create "$tmp/arm64" "$tmp/x86_64" -output "$out"
  rm -rf "$tmp"
}

build_universal "$DIR/bin/pdf_splitter" "$DIR/swift_tools/pdf_splitter.swift"
build_universal "$DIR/bin/media_splitter" "$DIR/swift_tools/media_splitter.swift"

echo "2/4 Building $APP_NAME.app bundle..."
rm -rf "$APP_BUNDLE"
mkdir -p "$MACOS_DIR" "$RES_APP_DIR/bin" "$RES_APP_DIR/splitter" "$RES_APP_DIR/web"

# App icon: built from assets/AppIcon.png (1024x1024, All Rights Reserved — see assets/LICENSE)
ICONSET="$(mktemp -d)/AppIcon.iconset"
mkdir -p "$ICONSET"
for px in 16 32 128 256 512; do
  sips -z $px $px "$DIR/assets/AppIcon.png" --out "$ICONSET/icon_${px}x${px}.png" >/dev/null
  sips -z $((px*2)) $((px*2)) "$DIR/assets/AppIcon.png" --out "$ICONSET/icon_${px}x${px}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$RES_DIR/AppIcon.icns"
rm -rf "$(dirname "$ICONSET")"

echo "3/4 Compiling native macOS WKWebView host..."
build_universal "$MACOS_DIR/$APP_NAME" -framework Cocoa -framework WebKit \
  "$DIR/swift_tools/mac_app.swift"

cat > "$CONTENTS_DIR/Info.plist" << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>ja</string>
  <key>CFBundleDisplayName</key>
  <string>Splitter for Gemini Notebook</string>
  <key>CFBundleExecutable</key>
  <string>Splitter for Gemini Notebook</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>io.github.jamk9977.splitter-for-gemini-notebook</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Splitter for Gemini Notebook</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.1.1</string>
  <key>CFBundleVersion</key>
  <string>3</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>CFBundleDocumentTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeName</key>
      <string>Any File</string>
      <key>CFBundleTypeRole</key>
      <string>Viewer</string>
      <key>LSItemContentTypes</key>
      <array>
        <string>public.data</string>
        <string>public.content</string>
      </array>
    </dict>
  </array>
</dict>
</plist>
PLIST

cp "$DIR/app.py" "$DIR/cli.py" "$RES_APP_DIR/"
cp "$DIR/splitter/"*.py "$RES_APP_DIR/splitter/"
cp "$DIR/web/index.html" "$RES_APP_DIR/web/"
cp "$DIR/bin/pdf_splitter" "$DIR/bin/media_splitter" "$RES_APP_DIR/bin/"
chmod +x "$MACOS_DIR/$APP_NAME" "$RES_APP_DIR/app.py" "$RES_APP_DIR/cli.py" "$RES_APP_DIR/bin/pdf_splitter" "$RES_APP_DIR/bin/media_splitter"

echo "4/4 Ad-hoc code signing $APP_NAME.app..."
codesign --force --deep --sign - "$APP_BUNDLE"

echo "Done: $APP_BUNDLE"
