#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p run logs
python="${FALAKUS_MONITOR_PYTHON:-worker/district/.venv/bin/python}"
test -x "$python"
interval="${FALAKUS_MONITOR_INTERVAL_SECONDS:-21600}"
if ! [[ "$interval" =~ ^[0-9]+$ ]] || (( interval < 1800 )); then
  echo 'Monitor interval must be at least 1800 seconds.' >&2
  exit 2
fi
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 GDAL_CACHEMAX=64
while true; do
  wait_seconds="$interval"
  if timeout 900 nice -n 15 "$python" -u scripts/monitor.py --day "$(TZ=Asia/Tashkent date +%F)" \
      --output web/data/monitor.json --district-output web/data/district-acquisitions.json \
      --target-output web/data/latest-target-evidence.json --pilot-every-hours 24; then
    "$python" -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["events"]))' web/data/monitor.json >run/alerts-feed.tmp
    mv run/alerts-feed.tmp run/alerts-feed.json
    if test "${FALAKUS_TELEGRAM_ENABLED:-0}" = 1; then
      "$python" scripts/alerts.py run/alerts-feed.json --send || true
    else
      "$python" scripts/alerts.py run/alerts-feed.json
    fi
    retry_seconds=$("$python" -c 'import json,sys; print(int(json.load(open(sys.argv[1])).get("retryAfterSeconds",0)))' web/data/monitor.json)
    if (( retry_seconds > wait_seconds )); then wait_seconds="$retry_seconds"; fi
  fi
  sleep "$wait_seconds"
done
