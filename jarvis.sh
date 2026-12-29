#!/bin/bash
# What the Jarvis app runs: start, show, stop or alive.
cd "$HOME/Jarvis" || exit 1
export PATH="$HOME/.local/bin:$PATH" PYTHONUNBUFFERED=1
DATA="$HOME/.jarvis"
running() { [ -f "$DATA/pid" ] && ps -p "$(cat "$DATA/pid")" -o command= 2>/dev/null | grep -q jarvis; }
case "$1" in
  start) mkdir -p "$DATA" && chmod 700 "$DATA" && exec .venv/bin/jarvis > "$DATA/log.txt" 2>&1 ;;
  show)  exec .venv/bin/jarvis --show >> "$DATA/log.txt" 2>&1 ;;
  stop)  if running; then kill "$(cat "$DATA/pid")"; fi ;;
  alive) running ;;
esac
