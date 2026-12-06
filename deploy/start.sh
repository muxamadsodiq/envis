#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p run logs
if test -s run/dashboard.pid && kill -0 "$(cat run/dashboard.pid)" 2>/dev/null; then
  printf 'Dashboard already listening\n'
else
  nohup python3 deploy/serve.py --port 8765 </dev/null >>logs/dashboard.log 2>&1 &
  echo "$!" > run/dashboard.pid
fi
for attempt in {1..10}; do
  if curl -fsS -o /dev/null http://127.0.0.1:8765/; then exit 0; fi
  sleep 0.3
done
printf 'E.N.V.I.S. listener did not start. See logs/dashboard.log\n' >&2
exit 1
