#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == --help ]]; then
    echo "Usage: ml/run_rtx.sh DATASET.npz OUTPUT_DIR TOTAL_EPOCHS [RESUME.pt]"
    exit 0
fi
if [[ $# -lt 3 || $# -gt 4 ]]; then
    echo "Usage: ml/run_rtx.sh DATASET.npz OUTPUT_DIR TOTAL_EPOCHS [RESUME.pt]" >&2
    exit 2
fi

dataset=$1
output=$2
epochs=$3
checkpoint=${4:-}
python_bin=${FOREST_PYTHON:-python3}
options=()

if [[ -z "$checkpoint" && -f "$output/latest.pt" ]]; then
    checkpoint="$output/latest.pt"
fi
if [[ -n "$checkpoint" ]]; then
    options+=(--resume "$checkpoint")
fi

if [[ ! -f "$dataset" || ( -n "$checkpoint" && ! -f "$checkpoint" ) ]]; then
    echo "The prepared dataset and any selected checkpoint must exist on this host." >&2
    exit 2
fi

"$python_bin" - <<'PY'
import torch
if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
    raise SystemExit("A CUDA PyTorch environment with BF16 and a visible GPU is required")
device = torch.cuda.get_device_name()
capability = torch.cuda.get_device_capability()
value = torch.ones((8, 8), device="cuda", dtype=torch.bfloat16)
assert float((value @ value)[0, 0]) == 8
print(f"{device}; compute capability {capability}; PyTorch {torch.__version__}; CUDA {torch.version.cuda}")
PY

exec "$python_bin" -m ml.train --dataset "$dataset" --output "$output" --epochs "$epochs" \
    --batch-size 2048 --device cuda --amp "${options[@]}"
