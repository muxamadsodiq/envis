"""Train or resume the PyTorch Sentinel-2 baseline on CPU or a CUDA GPU."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
from torch import nn

from ml.data import FEATURES, REFERENCE_NAMES, SPLITS, TEMPORAL_FEATURES

SEED = 42


def build_model(feature_count):
    return nn.Sequential(nn.Linear(feature_count, 64), nn.ReLU(), nn.Linear(64, 32),
                         nn.ReLU(), nn.Linear(32, 1), nn.Flatten(0, 1))


def write_json(path, value, indent=2):
    temporary = path.with_suffix(".json.tmp")
    with temporary.open("w") as output:
        json.dump(value, output, ensure_ascii=False, indent=indent, allow_nan=False)
        output.write("\n")
    temporary.replace(path)


def export_model(path, task, model, center, scale, threshold):
    layers = [
        dict(weight=layer.weight.detach().cpu().tolist(), bias=layer.bias.detach().cpu().tolist())
        for layer in model if isinstance(layer, nn.Linear)
    ]
    write_json(path, dict(format="sentinel2-mlp-v1", task=task, threshold=threshold,
                          features=FEATURES if task == "cover" else TEMPORAL_FEATURES,
                          center=center.cpu().tolist(), scale=scale.cpu().tolist(), layers=layers),
               indent=None)


def fraction(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def ranking_curve(target, score):
    if not target.size:
        empty = np.empty(0)
        return empty, empty, empty, None
    order = np.argsort(-score, kind="stable")
    scores = score[order]
    # A threshold accepts all equally scored samples together.
    ends = np.r_[np.flatnonzero(scores[:-1] != scores[1:]), scores.size - 1]
    tp = np.cumsum(target[order])[ends]
    fp = 1 + ends - tp
    positives = int(target.sum())
    precision = tp / (tp + fp)
    average_precision = float(np.sum(np.diff(np.r_[0, tp]) * precision) / positives) if positives else None
    f1 = 2 * tp / (positives + tp + fp)
    return scores[ends], precision, f1, average_precision


def metrics(target, score, threshold):
    positive = target.astype(bool)
    predicted = score >= threshold
    tp = int(np.sum(positive & predicted))
    fp = int(np.sum(~positive & predicted))
    fn = int(np.sum(positive & ~predicted))
    tn = int(np.sum(~positive & ~predicted))
    _, _, _, ap = ranking_curve(target, score)
    return dict(n=int(target.size), positives=tp + fn, negatives=tn + fp, tp=tp, fp=fp, fn=fn, tn=tn,
                precision=fraction(tp, tp + fp), recall=fraction(tp, tp + fn),
                f1=fraction(2 * tp, 2 * tp + fp + fn), accuracy=fraction(tp + tn, target.size),
                average_precision=round(ap, 6) if ap is not None else None)


def evaluate(model, features, device, batch_size):
    model.eval()
    with torch.inference_mode():
        return torch.cat([model(chunk.to(device)).sigmoid().cpu()
                          for chunk in features.split(batch_size)]).numpy()


def save_checkpoint(path, payload):
    temporary = path.with_suffix(".pt.tmp")
    torch.save(payload, temporary)
    temporary.replace(path)


def split_summary(dataset):
    description = {}
    for index, name in enumerate(SPLITS):
        mask = dataset["split"] == index
        labels = dataset["y"][mask]
        if not 0 < labels.sum() < labels.size:
            raise ValueError(f"{name} needs both label classes, got {labels.size} samples and {labels.sum()} positives")
        description[name] = dict(n=int(labels.size), positives=int(labels.sum()),
                                 spatial_blocks=int(np.unique(dataset["group"][mask], axis=0).shape[0]))
    return description


def check_split_groups(dataset):
    groups = [set(map(tuple, dataset["group"][dataset["split"] == idx])) for idx in range(len(SPLITS))]
    if any(groups[first] & groups[second] for first, second in ((0, 1), (0, 2), (1, 2))):
        raise ValueError("Spatial groups overlap across dataset splits")


def train(args, on_checkpoint=None):
    if min(args.epochs, args.batch_size, args.threads) < 1 or args.learning_rate <= 0:
        raise ValueError("Epochs, batch size, thread count, and learning rate must be positive")
    torch.manual_seed(SEED)
    torch.set_num_threads(args.threads)
    device = torch.device(args.device)
    if device.type == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA is unavailable in this PyTorch environment")
    if args.amp and (device.type != "cuda" or not torch.cuda.is_bf16_supported()):
        raise ValueError("--amp requires a CUDA device with bfloat16 support")

    with args.dataset.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    with np.load(args.dataset, allow_pickle=False) as file:
        metadata = json.loads(str(file["metadata"]))
        dataset = {name: file[name] for name in ("x", "y", "split", "year", "group")}
    task = metadata["task"]
    expected_features = FEATURES if task == "cover" else TEMPORAL_FEATURES
    if tuple(metadata["features"]) != expected_features:
        raise ValueError("The portable PyTorch model expects spectral features only. Use ml.retrain for context features.")
    check_split_groups(dataset)
    samples = split_summary(dataset)
    fold = dataset["split"]
    raw_x = torch.from_numpy(dataset["x"])
    train_indices = np.flatnonzero(fold == 0)
    center = raw_x[train_indices].mean(dim=0)
    scale = raw_x[train_indices].std(dim=0).clamp_min(.001)
    features = (raw_x - center) / scale
    labels = torch.from_numpy(dataset["y"]).float()

    model = build_model(features.shape[1]).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.learning_rate)
    positive_count = samples["train"]["positives"]
    weight = ((len(train_indices) - positive_count) / positive_count) ** .5
    loss = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(weight, device=device))
    config = dict(task=task, seed=SEED, batch_size=args.batch_size, learning_rate=args.learning_rate)
    latest = args.output / "latest.pt"
    start_epoch, best = 1, None
    if args.resume:
        checkpoint = torch.load(args.resume, map_location="cpu", weights_only=True)
        if checkpoint["format"] != "sentinel2-training-v1" or checkpoint["dataset_sha256"] != digest:
            raise ValueError("Resume requires the same prepared dataset and checkpoint format")
        if checkpoint["config"] != config:
            raise ValueError("Resume requires the same training batch size and learning rate")
        start_epoch, best = checkpoint["epoch"] + 1, checkpoint["best"]
        model.load_state_dict(checkpoint["model"])
        optimizer.load_state_dict(checkpoint["optimizer"])
        print(f"Resuming {task} at epoch {start_epoch}", flush=True)
    elif latest.exists():
        raise ValueError(f"{latest} exists. Resume from it or choose another output directory.")
    if args.epochs < start_epoch:
        raise ValueError(f"Set --epochs to at least {start_epoch} to continue training")
    args.output.mkdir(parents=True, exist_ok=True)
    valid_features = features[fold == 1]
    valid_labels = dataset["y"][fold == 1]
    test = fold == 2

    for epoch in range(start_epoch, args.epochs + 1):
        model.train()
        shuffle = torch.Generator().manual_seed(SEED + epoch)
        order = train_indices[torch.randperm(len(train_indices), generator=shuffle).numpy()]
        for indices in torch.from_numpy(order).split(args.batch_size):
            batch = features[indices].to(device)
            expected = labels[indices].to(device)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=args.amp):
                batch_loss = loss(model(batch), expected)
            batch_loss.backward()
            optimizer.step()

        valid_scores = evaluate(model, valid_features, device, args.batch_size)
        thresholds, _, f1, ap = ranking_curve(valid_labels, valid_scores)
        selected = int(f1.argmax())
        if best is None or (float(f1[selected]), ap) > (best["f1"], best["average_precision"]):
            best = dict(epoch=epoch, threshold=float(thresholds[selected]), f1=float(f1[selected]),
                        average_precision=ap,
                        model={key: value.detach().cpu().clone() for key, value in model.state_dict().items()})
        save_checkpoint(latest, dict(format="sentinel2-training-v1", epoch=epoch, dataset_sha256=digest,
                                     config=config, model=model.state_dict(), optimizer=optimizer.state_dict(),
                                     best=best))
        if on_checkpoint is not None:
            on_checkpoint()
        print(f"{task} epoch {epoch}/{args.epochs}: validation F1={f1[selected]:.4f}, AP={ap:.4f}", flush=True)

    model.load_state_dict(best["model"])
    test_scores = evaluate(model, features[test], device, args.batch_size)
    threshold = best["threshold"]
    test_labels = dataset["y"][test]
    test_years = dataset["year"][test]
    by_year = {}
    for year in np.unique(test_years):
        mask = test_years == year
        by_year[int(year)] = metrics(test_labels[mask], test_scores[mask], threshold)
    report = dict(
        status="trained", task=task, scope=metadata["scope"], reference=metadata.get("reference", REFERENCE_NAMES["cover" if task == "cover" else "hansen"]),
        reference_urls=metadata["reference_urls"], sentinel_scene_ids=metadata["sentinel_scene_ids"],
        imagery_years=sorted(map(int, metadata["sentinel_scene_ids"])), tiles=metadata["tiles"],
        crs=metadata["crs"], features=metadata["features"], splits=samples, threshold=threshold,
        selected_epoch=best["epoch"], trained_epochs=args.epochs, device=str(device),
        device_name=torch.cuda.get_device_name(device) if device.type == "cuda" else "CPU",
        torch_version=str(torch.__version__), trained_at=datetime.now(timezone.utc).isoformat(),
        parameters=sum(parameter.numel() for parameter in model.parameters()),
        validation=metrics(valid_labels, evaluate(model, valid_features, device, args.batch_size), threshold),
        test=metrics(test_labels, test_scores, threshold), test_by_year=by_year, dataset_sha256=digest,
    )
    if task == "loss":
        drop = -dataset["x"][test, TEMPORAL_FEATURES.index("delta_NDVI")]
        report["ndvi_rule_test"] = metrics(test_labels, drop, .18)
    export_model(args.output / f"{task}.json", task, model, center, scale, threshold)
    write_json(args.output / "metrics.json", report)
    print(json.dumps(report["test"], ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--epochs", type=int, default=24, help="Total epoch target, including resumed epochs")
    parser.add_argument("--batch-size", type=int, default=512)
    parser.add_argument("--learning-rate", type=float, default=.001)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--amp", action="store_true", help="Use CUDA bfloat16 autocast")
    train(parser.parse_args())


if __name__ == "__main__":
    main()
