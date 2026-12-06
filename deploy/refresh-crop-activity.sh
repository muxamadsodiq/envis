#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p run logs
exec 9>run/crop-activity-refresh.lock
flock -n 9 || exit 0
python="${FALAKUS_RASTER_PYTHON:-worker/district/.venv/bin/python}"
test -x "$python"

if [[ "${1:-}" != "--force" ]] && "$python" - <<'PY'
from datetime import datetime, timezone
import json
from pathlib import Path

from scripts.crop_activity import season_year

manifest = Path('web/data/crop-activity/manifest.json')
if not manifest.is_file():
    raise SystemExit(1)
published = json.loads(manifest.read_text())
available = all((Path('web') / published[key]).is_file() for key in ('overlay', 'raster'))
raise SystemExit(0 if available and published['year'] >= season_year(datetime.now(timezone.utc).date()) else 1)
PY
then
    exit 0
fi

exec timeout 1800 "$python" -u -m scripts.crop_activity
