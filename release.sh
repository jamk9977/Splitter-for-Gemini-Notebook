#!/usr/bin/env bash
# Build the app and create a ZIP for GitHub Releases in ./dist
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="Splitter for Gemini Notebook"
"$DIR/build.sh"
VERSION="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$DIR/$APP_NAME.app/Contents/Info.plist")"

mkdir -p "$DIR/dist"
ZIP="$DIR/dist/Splitter-for-Gemini-Notebook-$VERSION-macOS.zip"
rm -f "$ZIP"
# ditto keeps the bundle structure, permissions and code signature intact
ditto -c -k --sequesterRsrc --keepParent "$DIR/$APP_NAME.app" "$ZIP"
shasum -a 256 "$ZIP"
echo "Release archive: $ZIP"
