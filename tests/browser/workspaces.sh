#!/usr/bin/env bash
# `texai serve` in a browser: copies the two examples into a scratch directory,
# serves it, and drives headless Chrome through the page of workspaces and a
# workspace opened from it. No agent turns are sent, so this costs nothing.
#
#   tests/browser/workspaces.sh
#
# Requires: node >= 22 (for the global WebSocket) and Google Chrome.
# TEXAI_SHOTS=<directory> keeps a picture of each step.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PORT="${TEXAI_PORT:-8796}"
DEBUG_PORT="${CHROME_DEBUG_PORT:-9224}"
SCRATCH="$(mktemp -d)"

CHROME="${CHROME_PATH:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
if [ ! -x "$CHROME" ]; then
  CHROME="$(command -v google-chrome || command -v chromium || true)"
fi
if [ -z "$CHROME" ] || [ ! -x "$CHROME" ]; then
  echo "SKIP: Chrome not found (set CHROME_PATH to override)."
  exit 0
fi
if ! command -v node > /dev/null; then
  echo "SKIP: node not found."
  exit 0
fi

cd "$ROOT" || exit 1

if [ ! -f example/main.pdf ]; then
  echo "Building the example first..."
  (cd example && latexmk -pdf -synctex=1 -interaction=nonstopmode main.tex > /dev/null 2>&1)
fi

# What is served: a paper already built, a deck, a document two directories
# down, and a directory with nothing in it.
mkdir -p "$SCRATCH/papers/drafts/note" "$SCRATCH/papers/empty" "$SCRATCH/config"
cp -R example "$SCRATCH/papers/wage-paper"
cp -R example-slides "$SCRATCH/papers/talk"
printf '\\documentclass{article}\n\\begin{document}\nA note.\n\\end{document}\n' \
  > "$SCRATCH/papers/drafts/note/note.tex"

# And a project as a revision leaves it: several documents with long names in
# one directory, and more of them in the one below.
mkdir -p "$SCRATCH/papers/crowded/more"
for name in December_14_JMdraft_vs_revision1 December_14_JMdraft_vs_revision2 \
  LLMR_revision_vs_reports model_bargaining_no-volume_long_appendix_version; do
  printf '\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n' \
    > "$SCRATCH/papers/crowded/$name.tex"
done
for n in 1 2 3 4 5 6 7 8; do
  printf '\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n' \
    > "$SCRATCH/papers/crowded/more/response_to_the_referee_number_$n.tex"
done

cleanup() {
  [ -n "${CHROME_PID:-}" ] && kill "$CHROME_PID" 2> /dev/null && wait "$CHROME_PID" 2> /dev/null
  [ -n "${SERVER_PID:-}" ] && kill "$SERVER_PID" 2> /dev/null && wait "$SERVER_PID" 2> /dev/null
  # Chrome releases its profile a moment after exiting.
  sleep 1
  rm -rf "$SCRATCH" 2> /dev/null
}
trap cleanup EXIT

# Its own list of workspaces, so the machine's is not touched.
TEXAI_CONFIG_DIR="$SCRATCH/config" uv run texai serve "$SCRATCH/papers" --port "$PORT" \
  --no-update-check > "$SCRATCH/server.log" 2>&1 &
SERVER_PID=$!

for _ in $(seq 1 60); do
  curl -sf -m 1 "http://127.0.0.1:$PORT/api/workspaces" > /dev/null 2>&1 && break
  sleep 0.5
done

"$CHROME" --headless=new --disable-gpu --no-first-run \
  --user-data-dir="$SCRATCH/chrome" --window-size=1400,900 \
  --remote-debugging-port="$DEBUG_PORT" --remote-allow-origins='*' \
  "http://127.0.0.1:$PORT/" > "$SCRATCH/chrome.log" 2>&1 &
CHROME_PID=$!

sleep 3
TEXAI_PORT="$PORT" CHROME_DEBUG_PORT="$DEBUG_PORT" node "$ROOT/tests/browser/workspaces.mjs"
STATUS=$?
if [ "$STATUS" -ne 0 ]; then
  echo "--- server log ---"
  cat "$SCRATCH/server.log"
fi
exit "$STATUS"
