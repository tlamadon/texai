#!/bin/sh
# Build texai.app and the .dmg it is given out in. Runs on macOS only.
#
#   packaging/macos/build.sh VERSION OUTPUT_DIR
#
# The application is a small program (main.swift: a window with texai's page
# in it) and one other, `uv`, both for either kind of Mac. It holds no texai:
# uv fetches release VERSION on first start, and the Update button in texai
# changes which release that is (see packaging/launcher.sh). So this needs
# rebuilding only when the wrapper changes, though the release workflow builds
# it each time for the version it names.
#
# Not signed with an Apple Developer certificate: macOS asks the person to
# allow it once (System Settings > Privacy & Security > Open Anyway). It is
# given an ad-hoc signature, without which an Apple Silicon Mac will not run it.

set -eu

version=$1
out=$2
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
work=$(mktemp -d)
app="$work/texai.app"
res="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$res"

# The program, for Apple Silicon and Intel in one file.
for arch in arm64 x86_64; do
  swiftc -O -swift-version 5 -target "$arch-apple-macos12.0" \
    "$here/main.swift" -o "$work/texai-$arch"
done
lipo -create "$work/texai-arm64" "$work/texai-x86_64" -output "$app/Contents/MacOS/texai"

# uv, likewise.
base="https://github.com/astral-sh/uv/releases/latest/download"
for arch in aarch64 x86_64; do
  curl -LsSf "$base/uv-$arch-apple-darwin.tar.gz" | tar -xz -C "$work"
done
lipo -create \
  "$work/uv-aarch64-apple-darwin/uv" "$work/uv-x86_64-apple-darwin/uv" \
  -output "$res/uv"
chmod +x "$res/uv"

cp "$root/packaging/launcher.sh" "$here/start.sh" "$res/"
chmod +x "$res/launcher.sh" "$res/start.sh"
printf '%s\n' "$version" > "$res/version"

# texai's icon, at the sizes the Finder and the Dock ask for.
icons="$work/texai.iconset"
mkdir "$icons"
source="$root/src/texai/static/icon-512.png"
for size in 16 32 128 256; do
  double=$(( size * 2 ))
  sips -z "$size" "$size" "$source" --out "$icons/icon_${size}x${size}.png" > /dev/null
  sips -z "$double" "$double" "$source" --out "$icons/icon_${size}x${size}@2x.png" > /dev/null
done
sips -z 512 512 "$source" --out "$icons/icon_512x512.png" > /dev/null
iconutil -c icns "$icons" -o "$res/texai.icns"

cat > "$app/Contents/Info.plist" << PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>texai</string>
  <key>CFBundleDisplayName</key><string>texai</string>
  <key>CFBundleIdentifier</key><string>io.github.tlamadon.texai</string>
  <key>CFBundleExecutable</key><string>texai</string>
  <key>CFBundleIconFile</key><string>texai</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>CFBundleVersion</key><string>$version</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <!-- The page is texai on this machine, over plain HTTP on loopback. -->
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key><true/>
    <key>NSAllowsArbitraryLoadsInWebContent</key><true/>
  </dict>
</dict>
</plist>
PLIST
plutil -lint "$app/Contents/Info.plist"

# Ad-hoc: no certificate, but a signature all the same.
codesign --force --deep --sign - "$app"
codesign --verify --deep "$app"

# The disk image: the application, and the folder to drag it to.
stage="$work/dmg"
mkdir "$stage"
cp -R "$app" "$stage/"
ln -s /Applications "$stage/Applications"
mkdir -p "$out"
# hdiutil sizes the image from the folder and comes up short for one large
# file (uv), ending in "No space left on device": tell it the size, with room.
# It also fails now and then on a busy runner, so it is tried a few times.
size=$(( $(du -sm "$stage" | cut -f1) + 50 ))
made=no
for attempt in 1 2 3 4; do
  if hdiutil create -volname "texai" -srcfolder "$stage" -size "${size}m" -fs HFS+ \
    -ov -format UDZO "$out/texai-$version.dmg"; then
    made=yes
    break
  fi
  sleep 5
done
[ "$made" = yes ]
echo "built $out/texai-$version.dmg"
