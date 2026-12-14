#!/bin/sh
# Build texai.app and the .dmg it is given out in. Runs on macOS only.
#
#   packaging/macos/build.sh VERSION OUTPUT_DIR
#
# The application is a few kilobytes of script and one program, `uv`, for both
# kinds of Mac. It holds no texai: uv fetches release VERSION on first start,
# and the Update button in texai changes which release that is (see
# packaging/launcher.sh). So this is rebuilt only when the wrapper changes,
# though the release workflow builds it each time for the version it names.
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

# The applet: compiled to stay open, so it has a Dock icon and a Quit.
osacompile -s -o "$app" "$here/texai.applescript"
res="$app/Contents/Resources"

# uv, for Apple Silicon and Intel in one file.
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

# texai's own icon in place of the applet's.
icons="$work/texai.iconset"
mkdir "$icons"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" "$root/src/texai/static/icon-512.png" \
    --out "$icons/icon_${size}x${size}.png" > /dev/null
done
iconutil -c icns "$icons" -o "$res/applet.icns"

plist="$app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleName texai" "$plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string texai" "$plist" 2> /dev/null ||
  /usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName texai" "$plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string io.github.tlamadon.texai" "$plist" 2> /dev/null ||
  /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier io.github.tlamadon.texai" "$plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $version" "$plist" 2> /dev/null ||
  /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $version" "$plist"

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
