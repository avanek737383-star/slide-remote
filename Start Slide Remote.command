#!/bin/zsh

# Open a service page as a TAB in Safari's current window (not a new window).
# If Safari has no window open, a new window is created for the page.
# Falls back to plain `open` if the AppleScript route fails.
open_in_safari_tab() {
  local url="$1"
  if [ -d "/Applications/Safari.app" ]; then
    if osascript - "$url" <<'APPLESCRIPT'
on run argv
  set targetURL to item 1 of argv
  tell application "Safari"
    if (count of windows) > 0 then
      tell front window
        set current tab to (make new tab with properties {URL:targetURL})
      end tell
    else
      make new document with properties {URL:targetURL}
    end if
    activate
  end tell
end run
APPLESCRIPT
    then
      return 0
    fi
  fi
  open "$url"
}

# Slide Remote Launcher
clear

echo "=========================================================="
echo "  🎬 STARTING SLIDE REMOTE (APPLE WATCH / BROWSER CLICKER)"
echo "=========================================================="
echo ""

PORT=8765
LOCAL_URL="http://localhost:$PORT"

if nc -z 127.0.0.1 "$PORT" 2>/dev/null; then
  echo "ℹ️  Slide Remote is ALREADY RUNNING on $LOCAL_URL"
  exit 0
fi

SERVER_PID=""
CLEANED=0

cleanup() {
  # Single-shot shutdown. INT/TERM/HUP and EXIT all funnel here, but the
  # CLEANED guard makes every call after the first a no-op, and signals
  # are ignored while cleanup runs -- so one Ctrl+C prints the message
  # exactly once and extra presses are harmless. (The old trap ran
  # `kill 0`, which signalled this shell's own process group and
  # re-fired the trap in a loop, spamming "Shutting down..." forever.)
  if [[ "$CLEANED" == "1" ]]; then return 0; fi
  CLEANED=1
  trap '' INT TERM HUP
  echo ""
  echo "[Slide Remote] Shutting down..."
  if [[ -n "$SERVER_PID" ]]; then
    kill -TERM "$SERVER_PID" 2>/dev/null
    # Bounded wait: poll for ~5 s, then SIGKILL, then reap.
    local i
    for i in {1..50}; do
      kill -0 "$SERVER_PID" 2>/dev/null || break
      sleep 0.1
    done
    kill -KILL "$SERVER_PID" 2>/dev/null
    wait "$SERVER_PID" 2>/dev/null
  fi
  exit 0
}
trap cleanup INT TERM HUP
trap cleanup EXIT

python3 "$HOME/slide_remote.py" &
SERVER_PID=$!
wait "$SERVER_PID"
