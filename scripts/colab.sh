#!/usr/bin/env bash
# For the Colab notebook: installs and runs the app in the background, and gives its page a public address when asked to.
#
#   bash scripts/colab.sh          start whatever is not running yet
#   bash scripts/colab.sh stop     stop everything this script started
#
# Settings (environment variables): VIDEO_TRANSCRIPT_KEY, the code in the link, which is required because the page shows
# the folders and videos here; VIDEO_TRANSCRIPT_PAGE=1 for the public address; VIDEO_TRANSCRIPT_LOGS for logs, process ids,
# the address (tunnel.url) and cloudflared. The app reads the others itself (__main__.py). It works on its list without
# the address, so this does not fail when that is late: tunnel.url is empty until it answers.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOGS="${VIDEO_TRANSCRIPT_LOGS:?}"
PORT=8420
CLOUDFLARED_VERSION=2026.11.2
CLOUDFLARED_SHA256=56f13335143ec0e22772963290683a84a04114a35ec64cbc794a4d39ff9bb8cf
mkdir -p "$LOGS"

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
running() { [[ -f "$LOGS/$1.pid" ]] && kill -0 "$(cat "$LOGS/$1.pid")" 2>/dev/null; }
answers() { curl -s -o /dev/null -m 5 "http://127.0.0.1:$PORT/"; } # also when it only says that the key is missing

# Each one gets its own process group, so stopping it also stops what it started.
launch() {
  local name=$1
  shift
  setsid nohup "$@" >"$LOGS/$name.log" 2>&1 </dev/null &
  echo $! >"$LOGS/$name.pid"
}

stop() {
  local name=${1:?} pid i
  pid=$(cat "$LOGS/$name.pid")
  kill -- "-$pid" 2>/dev/null || true
  for ((i = 0; i < 20; i++)); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
  kill -9 -- "-$pid" 2>/dev/null || true
  rm -f "${LOGS:?}/${name:?}.pid"
}

if [[ ${1:-} == stop ]]; then
  stopped=0
  for name in tunnel app; do
    if running "$name"; then
      stop "$name"
      echo "Stopped the $name."
      stopped=1
    fi
  done
  ((stopped)) || echo "Nothing was running."
  exit 0
fi

if running app && answers; then
  echo "The app is already running."
else
  key=${VIDEO_TRANSCRIPT_KEY:-}
  ((${#key} >= 20)) || die "VIDEO_TRANSCRIPT_KEY needs 20 or more characters."
  if running app; then stop app; fi
  launch app bash "$REPO_DIR/start.sh"
  # What the installation says, until the app is there.
  tail -n +1 -f "$LOGS/app.log" 2>/dev/null &
  shown=$!
  trap 'kill "$shown" 2>/dev/null || true' EXIT
  for ((i = 0; i < 900; i++)); do
    if answers; then break; fi
    running app || { sleep 1; die "The app stopped; see above."; }
    sleep 1
  done
  ((i < 900)) || die "The app did not start within 15 minutes; see above."
  sleep 2
  { kill "$shown" && wait "$shown"; } 2>/dev/null || true
  running app || die "The app stopped; see above."
fi

if [[ ${VIDEO_TRANSCRIPT_PAGE:-} != 1 ]]; then
  if running tunnel; then stop tunnel; fi
  exit 0
fi

cloudflared="$LOGS/cloudflared"
if [[ ! -x $cloudflared ]]; then
  curl -fsSL --retry 3 -o "$cloudflared.part" "https://github.com/cloudflare/cloudflared/releases/download/$CLOUDFLARED_VERSION/cloudflared-linux-amd64"
  echo "$CLOUDFLARED_SHA256  $cloudflared.part" | sha256sum -c --quiet - || die "The checksum of the cloudflared download is wrong."
  chmod +x "$cloudflared.part"
  mv "$cloudflared.part" "$cloudflared"
fi
if ! running tunnel; then
  : >"$LOGS/tunnel.url"
  # The tunnel has no use for the key.
  launch tunnel env -u VIDEO_TRANSCRIPT_KEY bash "$REPO_DIR/scripts/tunnel.sh" "$cloudflared" "$LOGS" "$PORT"
fi
echo "Waiting for Cloudflare to put the public address online."
for ((i = 0; i < 60; i++)); do
  if [[ -s "$LOGS/tunnel.url" ]]; then exit 0; fi
  running tunnel || { tail -20 "$LOGS/tunnel.log"; die "The tunnel stopped; see above."; }
  sleep 1
done
echo "It is not online yet, which can take 15 minutes. The app works on its list meanwhile."
