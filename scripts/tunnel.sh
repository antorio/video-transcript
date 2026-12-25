#!/usr/bin/env bash
# Keeps a public https://….trycloudflare.com address for the page. colab.sh runs this in the background:
#
#   bash scripts/tunnel.sh <cloudflared> <log folder> <port>
#
# cloudflared prints an address before Cloudflare's DNS has it, which can take from seconds to a quarter of an hour. So
# another tunnel is opened every minute next to those still waiting, the first address that answers goes to tunnel.url,
# and the others are closed. When that tunnel ends, it starts again. A browser that asks too early keeps "server not
# found" for a minute, so an address is only given out once it answers from here.
set -uo pipefail
cloudflared=$1
LOGS=$2
PORT=$3
MOST=6
pids=(0 0 0 0 0 0 0) # from 1

alive() { ((pids[$1])) && kill -0 "${pids[$1]}" 2>/dev/null; }

while true; do
  : >"$LOGS/tunnel.url"
  winner=0
  next=$SECONDS
  while ((winner == 0)); do
    for ((n = 1; n <= MOST; n++)); do
      if alive "$n"; then
        address=$(grep -aoE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOGS/tunnel-$n.log" | head -1)
        [[ -n $address ]] || continue
        # Without the key the app itself answers 403. Cloudflare's own errors are 5xx.
        code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$address/")
        if [[ $code =~ ^[1-4][0-9][0-9]$ ]]; then
          winner=$n
          break
        fi
      elif ((SECONDS >= next)); then
        # Cloudflare refuses new tunnels for a while now and then, and cloudflared then exits; this place is used again.
        "$cloudflared" tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" >"$LOGS/tunnel-$n.log" 2>&1 </dev/null &
        pids[n]=$!
        next=$((SECONDS + 60))
        echo "$(date +%T) opened tunnel $n"
      fi
    done
    ((winner)) || sleep 5
  done
  for ((n = 1; n <= MOST; n++)); do
    if ((n != winner)) && alive "$n"; then kill "${pids[n]}"; fi
  done
  echo "$address" >"$LOGS/tunnel.url"
  echo "$(date +%T) $address answers (tunnel $winner)"
  wait "${pids[winner]}"
  echo "$(date +%T) tunnel $winner ended"
done
