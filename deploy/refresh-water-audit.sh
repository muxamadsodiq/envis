#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p run
python="${FALAKUS_RASTER_PYTHON:-worker/district/.venv/bin/python}"
test -x "$python"
exec 9>run/water-audit.lock
flock -n 9 || exit 0
export GDAL_CACHEMAX=64 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
while true; do
  pending="$("$python" - <<'PY'
import json
from pathlib import Path

directory = Path("web/data/forest")
try:
    generation = json.loads((directory / "district/manifest.json").read_text())["generated_at"]
except (OSError, ValueError, KeyError):
    raise SystemExit(0)
for name, file, key in (("water", "water-crosscheck.json", "generated_from"),
                        ("protected", "protected-area-annual.json", "districtGeneration")):
    try:
        existing = json.loads((directory / "context" / file).read_text())[key]
    except (OSError, ValueError, KeyError):
        existing = None
    if generation != existing:
        print(name)
PY
  )"
  for product in $pending; do
    case $product in
      water) timeout 300 nice -n 12 "$python" -u scripts/water_crosscheck.py \
        --snapshot web/data/forest/district --output web/data/forest/context || true ;;
      protected) timeout 60 nice -n 12 "$python" -m scripts.district_protected_summary || true ;;
    esac
  done
  if [[ "${1:-}" == "--once" ]]; then exit 0; fi
  sleep 60
done
