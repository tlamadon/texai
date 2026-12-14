#!/bin/sh
# What the application runs: texai's launcher, with a PATH an application
# started from the Finder does not have.
#
#   start.sh RESOURCES STATE_DIR DOCUMENTS
#
# The Finder gives an application a bare PATH: no TeX (/Library/TeX/texbin), no
# Homebrew, no `claude`. texai needs latexmk, synctex and claude, so the PATH
# of the user's own login shell is asked for, and the usual places are added in
# case that shell says nothing.

res=$1
state=$2
docs=$3

shell=${SHELL:-/bin/zsh}
login=$("$shell" -lic 'printf %s "$PATH"' 2> /dev/null | tail -n 1)
PATH="${login:+$login:}/Library/TeX/texbin:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.claude/local:$HOME/.npm-global/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PATH

exec /bin/sh "$res/launcher.sh" "$res/uv" "$state" "$(cat "$res/version")" serve "$docs"
