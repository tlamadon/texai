#!/usr/bin/env bash
# The PNG icons, drawn from src/texai/static/favicon.svg with headless Chrome:
#
#   icon-192.png, icon-512.png   the icon as it is, for a phone's home screen
#   apple-touch-icon.png         the same on a square with no corners cut: an
#                                iPhone rounds the corners itself, and paints
#                                black where a picture is transparent
#
#   docs/icons.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATIC="$ROOT/src/texai/static"
CHROME="${CHROME_PATH:-$(command -v google-chrome || command -v chromium)}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

shot() { # <svg> <size> <png>
  printf '<!doctype html><style>html,body{margin:0;background:transparent}img{display:block}</style><img src="%s" width="%s" height="%s">' \
    "$1" "$2" "$2" > "$WORK/page.html"
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --default-background-color=00000000 \
    --window-size="$2,$2" --screenshot="$3" "file://$WORK/page.html" > /dev/null 2>&1
}

cp "$STATIC/favicon.svg" "$WORK/icon.svg"
# The tile, taken out to the edges of the square.
sed -e 's|<rect id="tile"[^>]*/>|<rect width="32" height="32" fill="#23272d"/>|' \
    -e 's|<clipPath id="inside">.*</clipPath>|<clipPath id="inside"><rect width="32" height="32"/></clipPath>|' \
    "$STATIC/favicon.svg" > "$WORK/square.svg"

shot "$WORK/icon.svg" 192 "$STATIC/icon-192.png"
shot "$WORK/icon.svg" 512 "$STATIC/icon-512.png"
shot "$WORK/square.svg" 180 "$STATIC/apple-touch-icon.png"
echo "drawn: icon-192.png icon-512.png apple-touch-icon.png"
