#!/bin/bash
# Installs Jarvis as an app on this Mac, then opens it. Safe to run again to update.
set -euo pipefail
cd "$(dirname "$0")"
step() { printf '\n\033[1m%s\033[0m\n' "$1"; }

if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then
  echo "Jarvis needs a Mac with Apple Silicon (M1 or later)."; exit 1
fi
if [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 14 ]; then
  echo "Jarvis needs macOS 14 or later. Update in System Settings > General > Software Update."; exit 1
fi

# When you click Update inside Jarvis, there's no Terminal, so it can only change Jarvis's own folder.
UPDATE="${JARVIS_UPDATE:-}"
if [ -n "$UPDATE" ] && ! cmp -s Jarvis.applescript "$HOME/Jarvis/Jarvis.applescript"; then
  echo "This update has to be installed from Terminal."; exit 3
fi
APPS=/Applications; [ -w "$APPS" ] || APPS="$HOME/Applications"
APP="$APPS/Jarvis.app"

# Close an older Jarvis if one is running. Leave anything else alone.
for pid in $(lsof -ti tcp:8765 -sTCP:LISTEN 2>/dev/null || true); do
  if ps -p "$pid" -o command= | grep -qi jarvis; then
    echo "Closing the Jarvis that's running."; kill "$pid"; sleep 2
  else
    echo "Another program is using port 8765, which Jarvis needs. Restart your Mac and try again."; exit 1
  fi
done
# The app itself quits a few seconds after Jarvis stops. Wait, so that opening it again starts it fresh.
for _ in $(seq 20); do pgrep -f "/Jarvis.app/Contents/MacOS/" >/dev/null || break; sleep 1; done

export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
  step "1 of 4: Getting uv, which sets up Python for Jarvis"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

step "2 of 4: Installing Jarvis. The first time takes a few minutes."
mkdir -p "$HOME/Jarvis"
if [ -n "$UPDATE" ]; then
  OLD="$HOME/.jarvis/before-update"
  rm -rf "$OLD"; mkdir -p "$OLD"
  (cd "$HOME/Jarvis" && cp -R src pyproject.toml uv.lock jarvis.sh "$OLD/")
  undo() {
    trap - ERR
    echo "That didn't work. Putting the old version back."
    rm -rf "$HOME/Jarvis/src"; cp -R "$OLD/." "$HOME/Jarvis/"
    (cd "$HOME/Jarvis" && uv sync --frozen --no-dev) || true
    echo failed > "$HOME/.jarvis/update-failed"
    open "$APP"; exit 1
  }
  trap undo ERR
fi
rm -rf "$HOME/Jarvis/src"
cp -R src assets pyproject.toml uv.lock README.md jarvis.sh Jarvis.applescript "$HOME/Jarvis/"
cd "$HOME/Jarvis"
uv sync --frozen --no-dev
.venv/bin/playwright install --no-shell chromium

.venv/bin/python -c "import jarvis.app"  # make sure it can start before switching to it
if [ -n "$UPDATE" ]; then open "$APP"; echo "Updated."; exit 0; fi

step "3 of 4: Making the app"
mkdir -p "$APPS"
PLIST="$APP/Contents/Info.plist"
if [ -e "$APP" ] && ! grep -aq local.jarvis.student "$PLIST" 2>/dev/null; then
  echo "There's already a different app called Jarvis in $APPS. Rename it, then run this again."; exit 1
fi
# Rebuild only when it changed, so the Mac doesn't ask for permissions again after every update.
if ! cmp -s Jarvis.applescript "$APP/Contents/Resources/made-from.txt"; then
  rm -rf "$APP"
  osacompile -s -o "$APP" Jarvis.applescript
  put() { plutil -replace "$1" -string "$2" "$PLIST"; }
  put CFBundleIdentifier local.jarvis.student
  put CFBundleName Jarvis
  put NSMicrophoneUsageDescription "Jarvis listens for \"Hey Jarvis\". Your voice stays on this Mac."
  put NSAppleEventsUsageDescription "Jarvis reads and sends your email and texts when you ask."
  put NSContactsUsageDescription "Jarvis looks up who you want to text or email."
  plutil -remove CFBundleIconName "$PLIST" 2>/dev/null || true
  rm -f "$APP/Contents/Resources/Assets.car"
  cp assets/Jarvis.icns "$APP/Contents/Resources/$(plutil -extract CFBundleIconFile raw "$PLIST" | sed 's/\.icns$//').icns"
  cp Jarvis.applescript "$APP/Contents/Resources/made-from.txt"
  chmod a-w "$APP/Contents/Resources/Scripts/main.scpt"
  codesign --force --sign - "$APP"
fi
ln -sfn "$APP" "$HOME/Desktop/Jarvis"
rm -f "$HOME/Desktop/Jarvis.command"  # the old way of starting Jarvis

step "4 of 4: Signing in to Claude"
.venv/bin/jarvis --sign-in
open "$APP"
printf '\n\033[1mDone.\033[0m Jarvis is opening. You can close this window.\nNext time, double-click Jarvis on your Desktop.\n'
