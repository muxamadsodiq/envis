#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p run logs
python="${FALAKUS_RASTER_PYTHON:-worker/district/.venv/bin/python}"
test -x "$python"
exec 9>run/vegetation-refresh.lock
flock -n 9 || exit 0
while true; do
  year="$(date -u +%Y)"
  month="$((10#$(date -u +%m)))"
  years=("$year")
  months=("$month")
  if (( month == 1 )); then
    years+=("$((year - 1))")
    months+=(12)
  else
    months+=("$((month - 1))")
  fi
  if (( month == 6 || month == 7 )); then months+=(5 6); fi
  state=published
  if ! timeout 1800 "$python" -u scripts/vegetation_timeline.py --years "${years[@]}" --months "${months[@]}" --cache run/modis; then
    state=archive_check_failed
  elif ! "$python" scripts/ndvi_outlook.py; then
    state=outlook_refresh_failed
  fi
  eight_state=published
  if ! timeout 1800 "$python" -u scripts/vegetation_eight_day.py --years "${years[@]}" --months "${months[@]}"; then
    eight_state=archive_check_failed
  fi
  "$python" - "$state" "$eight_state" <<'PY'
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

directory = Path("web/data")
observations = json.loads((directory / "vegetation.json").read_text())["monthly"]
last = max(row["endDate"] for row in observations)
eight_file = directory / "vegetation-eight.json"
eight_periods = json.loads(eight_file.read_text())["periods"] if eight_file.is_file() else []
checked_at = datetime.now(timezone.utc).isoformat()
target = directory / "vegetation-refresh.json"
temporary = target.with_suffix(".tmp")
temporary.write_text(json.dumps({"checkedAt": checked_at, "latestObservationEnded": last, "status": sys.argv[1],
                                 "eightDay": {"checkedAt": checked_at, "status": sys.argv[2],
                                              "latestObservationEnded": max((row["endDate"] for row in eight_periods), default=None)}}) + "\n")
temporary.replace(target)
PY
  if [[ "${1:-}" == "--once" ]]; then exit 0; fi
  sleep 21600
done
