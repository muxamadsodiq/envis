"""Join an independently collected summer to the primary district cache."""

import argparse
import json
from pathlib import Path
import time


def promote(source, target, year):
    origin = source / str(year)
    destination = target / str(year)
    if destination.exists():
        print(f"The primary collector has started {year}; the alternate result remains in {source}", flush=True)
        return False
    result = json.loads((origin / "summary.json").read_text())
    composites = sorted((source / "composites").glob(f"*-{year}.npz"))
    if len(composites) != result["blocks_processed"] or not result["coverage_pct"]:
        raise ValueError(f"{year} does not contain a usable completed alternate mosaic")
    output = target / "composites"
    output.mkdir(exist_ok=True)
    # Make every atomically completed composite readable before exposing the
    # summer's summary to the primary collector and publisher.
    for composite in composites:
        link = output / composite.name
        try:
            link.hardlink_to(composite)
        except FileExistsError:
            if not link.samefile(composite):
                raise ValueError(f"Primary output already exists for {composite.name}") from None
    origin.rename(destination)
    print(f"Promoted {year}: {result['coverage_pct']:.3f}% measured coverage in {len(composites)} processed blocks", flush=True)
    return True


def wait_then_promote(source, target, year, pid_file):
    pid = int(pid_file.read_text())
    process = Path(f"/proc/{pid}")
    deadline = time.monotonic() + 7200
    summary = source / str(year) / "summary.json"
    while not summary.is_file():
        try:
            command = (process / "cmdline").read_bytes().split(b"\0")
        except OSError:
            command = []
        if b"district_collect.py" not in command or str(source).encode() not in command:
            raise SystemExit("Alternate collector exited without producing a summer summary")
        if time.monotonic() >= deadline:
            raise SystemExit("Alternate collector exceeded the promotion window")
        time.sleep(20)
    promote(source, target, year)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--pid-file", type=Path, required=True)
    args = parser.parse_args()
    wait_then_promote(args.source, args.target, args.year, args.pid_file)


if __name__ == "__main__":
    main()
