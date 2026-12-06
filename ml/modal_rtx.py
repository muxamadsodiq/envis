"""Plan or explicitly launch one bounded Modal RTX PRO 6000 training job."""

import argparse
import json
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
import re

GPU = "RTX-PRO-6000"
STARTUP_SECONDS = 90
TRAINING_SECONDS = 120
SCALEDOWN_SECONDS = 2
CPU_REQUEST = 2
MEMORY_MIB = 4096
VOLUME_PATH = Path("/forest-data")
# Published Modal unit rates, reviewed 2026-12-05.
GPU_USD_PER_SECOND = Decimal("0.000942")
CPU_USD_PER_CORE_SECOND = Decimal("0.0000131")
MEMORY_USD_PER_GIB_SECOND = Decimal("0.00000222")
COST_RESERVE_USD = Decimal("0.05")


def spend_estimate(gpu_rate):
    seconds = STARTUP_SECONDS + TRAINING_SECONDS + SCALEDOWN_SECONDS
    metered = seconds * (gpu_rate + CPU_REQUEST * CPU_USD_PER_CORE_SECOND
                        + Decimal(MEMORY_MIB) / 1024 * MEMORY_USD_PER_GIB_SECOND)
    return (metered + COST_RESERVE_USD).quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def run_paths(run_id, task):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", run_id):
        raise ValueError("Run ID must contain 1–48 lowercase letters, numbers, dashes or underscores")
    if task not in ("cover", "loss"):
        raise ValueError("Task must be cover or loss")
    inputs = VOLUME_PATH / "inputs" / run_id
    output = VOLUME_PATH / "runs" / run_id / task
    return inputs / f"{task}.npz", output, inputs / f"{task}-resume.pt"


def train_remote(run_id, task, epochs, volume_name):
    import modal
    import numpy as np
    import torch

    from ml.train import train

    dataset, output, seed_checkpoint = run_paths(run_id, task)
    if not dataset.is_file():
        raise FileNotFoundError(dataset)
    with np.load(dataset, allow_pickle=False) as file:
        if json.loads(str(file["metadata"]))["task"] != task:
            raise ValueError("Dataset task differs from requested model")
    if not torch.cuda.is_available() or torch.cuda.get_device_capability() != (12, 0):
        raise RuntimeError("Expected an available RTX PRO 6000 Blackwell CUDA device")
    device_name = torch.cuda.get_device_name()
    if "RTX PRO 6000" not in device_name or not torch.cuda.is_bf16_supported():
        raise RuntimeError(f"Expected an RTX PRO 6000 with BF16, got {device_name}")
    probe = torch.ones((8, 8), device="cuda", dtype=torch.bfloat16)
    if float((probe @ probe)[0, 0]) != 8:
        raise RuntimeError("Unexpected BF16 CUDA matrix result")
    print(f"{device_name}; CUDA {torch.version.cuda}; PyTorch {torch.__version__}", flush=True)

    volume = modal.Volume.from_name(volume_name, create_if_missing=False)
    candidates = (output / "latest.pt", seed_checkpoint)
    resume = next((path for path in candidates if path.is_file()), None)
    args = argparse.Namespace(dataset=dataset, output=output, resume=resume, epochs=epochs,
                              threads=2, device="cuda", amp=True, batch_size=2048, learning_rate=.001)
    train(args, on_checkpoint=volume.commit)
    volume.commit()
    return json.loads((output / "metrics.json").read_text())


def make_app(volume_name):
    import modal

    volume = modal.Volume.from_name(volume_name, create_if_missing=False)
    image = (modal.Image.debian_slim(python_version="3.12")
             .pip_install("torch==2.10.0", index_url="https://download.pytorch.org/whl/cu128")
             .pip_install("numpy>=1.26,<3", "rasterio>=1.4,<2", "affine>=2.4,<4")
             .add_local_python_source("ml"))
    app = modal.App("foruzspase-forest-rtx")
    launch = app.function(
        image=image, gpu=GPU, volumes={str(VOLUME_PATH): volume},
        cpu=(CPU_REQUEST, CPU_REQUEST), memory=(MEMORY_MIB, MEMORY_MIB),
        timeout=TRAINING_SECONDS, startup_timeout=STARTUP_SECONDS, retries=0,
        min_containers=0, max_containers=1, buffer_containers=0, scaledown_window=SCALEDOWN_SECONDS,
        single_use_containers=True,
    )(train_remote)
    return app, launch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--volume", required=True, help="An already-created Modal Volume")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--task", choices=("cover", "loss"), required=True)
    parser.add_argument("--epochs", type=int, required=True, help="Total target epochs including prior runs")
    parser.add_argument("--budget-usd", type=Decimal, help="Available amount verified on the Modal workspace")
    parser.add_argument("--gpu-usd-per-second", type=Decimal, default=GPU_USD_PER_SECOND)
    parser.add_argument("--launch", action="store_true", help="Make one GPU call after checking the cost estimate")
    args = parser.parse_args()
    if args.epochs < 1 or not args.gpu_usd_per_second.is_finite() or args.gpu_usd_per_second <= 0:
        parser.error("Epochs and GPU price must be positive")
    if args.budget_usd is not None and (not args.budget_usd.is_finite() or args.budget_usd < 0):
        parser.error("Budget must be a finite, nonnegative amount")
    try:
        dataset, output, seed = run_paths(args.run_id, args.task)
    except ValueError as error:
        parser.error(str(error))
    estimated_usd = spend_estimate(args.gpu_usd_per_second)
    plan = dict(gpu=GPU, volume=args.volume, dataset=str(dataset), output=str(output),
                optional_resume=str(seed), epoch_target=args.epochs, startup_timeout=STARTUP_SECONDS,
                training_timeout=TRAINING_SECONDS, max_containers=1, warm_containers=0, retries=0,
                estimated_spend_with_reserve_usd=str(estimated_usd), launch=args.launch)
    print(json.dumps(plan, indent=2), flush=True)
    if not args.launch:
        return
    if args.budget_usd is None or args.budget_usd < estimated_usd:
        parser.error(f"Verified workspace budget of at least USD {estimated_usd} is required")
    import modal
    with modal.enable_output():
        app, launch = make_app(args.volume)
        with app.run():
            result = launch.remote(args.run_id, args.task, args.epochs, args.volume)
    print(json.dumps(result["test"], indent=2), flush=True)


if __name__ == "__main__":
    # Keep the remote callable importable by its package name in the container.
    from ml.modal_rtx import main

    main()
