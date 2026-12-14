#!/bin/sh
# Run texai at the version this machine is on, and change that version when
# texai asks.
#
#   launcher.sh UV STATE_DIR DEFAULT_VERSION [texai arguments...]
#
# UV is the uv program to run texai with. STATE_DIR is where the version to run
# is kept, in a file `version` (DEFAULT_VERSION the first time). texai is told
# of the directory (TEXAI_LAUNCHER_STATE); its Update button writes the release
# it wants to `want` there and stops with status 75. That release is then
# started in its place, and becomes the version to run. If it stops again within
# a minute with an error, the one before is put back: an update that will not
# start must not leave the machine without texai.
#
# TEXAI_LAUNCHER_UV_ARGS adds arguments to uv (an index, --offline): for tests.
# Plain sh: macOS's own /bin/sh runs this.

set -u

if [ "$#" -lt 3 ]; then
  echo "usage: launcher.sh UV STATE_DIR DEFAULT_VERSION [texai arguments...]" >&2
  exit 2
fi
uv=$1
state=$2
default=$3
shift 3

mkdir -p "$state" || exit 1
[ -s "$state/version" ] || printf '%s\n' "$default" > "$state/version"
TEXAI_LAUNCHER_STATE=$state
export TEXAI_LAUNCHER_STATE

# A release is digits and dots: what is read from a file ends up in a command.
plain() {
  case "$1" in
    "" | *[!0-9.]*) return 1 ;;
    *) return 0 ;;
  esac
}

child=""
stop() {
  [ -n "$child" ] && kill "$child" 2> /dev/null
  wait "$child" 2> /dev/null
  exit 0
}
trap stop INT TERM HUP

previous=""
first=1
while :; do
  version=$(head -n 1 "$state/version" | tr -d '[:space:]')
  if ! plain "$version"; then
    echo "launcher: $state/version does not hold a release; using $default" >&2
    version=$default
    printf '%s\n' "$version" > "$state/version"
  fi
  rm -f "$state/want"
  began=$(date +%s)
  echo "launcher: starting texai $version"
  # The page is opened once: after an update it comes back by itself. And not
  # at all for a launcher that shows the page itself (TEXAI_LAUNCHER_NO_OPEN).
  if [ "$first" -eq 1 ] && [ -z "${TEXAI_LAUNCHER_NO_OPEN:-}" ]; then
    # shellcheck disable=SC2086
    "$uv" tool run ${TEXAI_LAUNCHER_UV_ARGS:-} --from "texai==$version" texai "$@" --open &
  else
    # shellcheck disable=SC2086
    "$uv" tool run ${TEXAI_LAUNCHER_UV_ARGS:-} --from "texai==$version" texai "$@" &
  fi
  child=$!
  wait "$child"
  code=$?
  child=""
  first=0
  lasted=$(( $(date +%s) - began ))

  if [ "$code" -eq 75 ] && [ -s "$state/want" ]; then
    wanted=$(head -n 1 "$state/want" | tr -d '[:space:]')
    if plain "$wanted"; then
      echo "launcher: texai $version asked for $wanted"
      previous=$version
      printf '%s\n' "$wanted" > "$state/version"
      continue
    fi
    echo "launcher: ignoring a request for '$wanted'" >&2
    continue
  fi
  if [ -n "$previous" ] && [ "$code" -ne 0 ] && [ "$lasted" -lt 60 ]; then
    echo "launcher: texai $version would not start (status $code); back to $previous" >&2
    printf '%s\n' "$previous" > "$state/version"
    previous=""
    continue
  fi
  previous=""
  exit "$code"
done
