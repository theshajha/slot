#!/bin/sh
# What npm puts on the PATH as slot, useslot and slot-chrome.
# On a Mac it starts slot.py. Anywhere else, and on a Mac without Apple's command line tools, "slot run" just runs the command.
name=${0##*/}
me=$0
while [ -L "$me" ]; do
  to=$(readlink "$me")
  case $to in /*) me=$to ;; *) me=${me%/*}/$to ;; esac
done
if [ "$(uname -s)" = Darwin ]; then
  if /usr/bin/xcode-select -p >/dev/null 2>&1; then
    [ "$name" = slot-chrome ] && set -- chrome "$@"
    exec /usr/bin/python3 "${me%/*}/../slot.py" "$@"
  fi
  why="Slot needs Apple's command line tools. Run: xcode-select --install"
else
  why="Slot takes turns on macOS only."
fi
if [ "$1" = run ] && [ $# -gt 1 ]; then
  shift
  [ "$1" = -- ] && shift
  exec "$@"
fi
[ "$1" = hook ] && exit 0
echo "[slot] $why Here, \"slot run\" just runs the command." >&2
[ "$name" != slot-chrome ]
