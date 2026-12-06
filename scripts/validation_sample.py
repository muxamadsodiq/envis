"""Create a spatially distributed, blinded reference sample from paired observations."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.warp import transform


def choose(binary, cover, grid, count, seed):
    random = np.random.default_rng(seed)
    cells = set()
    samples = []
    for label in (1, 0):
        before = len(samples)
        eligible = (binary == label) & (cover == 1)
        flat = np.flatnonzero(eligible)
        random.shuffle(flat)
        for index in flat:
            row, column = np.unravel_index(index, binary.shape)
            east, north = grid * (column + 0.5, row + 0.5)
            group = (int(east // 1500), int(north // 1500))
            if group in cells:
                continue
            cells.add(group)
            samples.append((east, north, label))
            if len(samples) - before == count:
                break
        if len(samples) - before != count:
            raise ValueError(f'Insufficient separated observations in class {label}')
    random.shuffle(samples)
    return samples


def run(data, blind, key, count):
    manifest = json.loads((data/'manifest.json').read_text())
    with rasterio.open(data/'ndvi-loss.tif') as loss, rasterio.open(data/'forest-2018.tif') as cover:
        if (loss.shape,loss.crs,loss.transform) != (cover.shape,cover.crs,cover.transform):
            raise ValueError('Input rasters must share the same grid')
        samples = choose(loss.read(1), cover.read(1), loss.transform, count, 20251205)
        x,y = transform(loss.crs,'EPSG:4326',[p[0] for p in samples],[p[1] for p in samples])
    records = [(f'BOS-R{i:03}',round(lon,7),round(lat,7),item[2])
               for i, (lon,lat,item) in enumerate(zip(x,y,samples),1)]
    for path in (blind,key):
        path.parent.mkdir(parents=True,exist_ok=True)
    with blind.open('w',newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['id','longitude','latitude','reference_loss','image_dates','image_source','notes'])
        writer.writerows([identifier,lon,lat,'','','',''] for identifier,lon,lat,_ in records)
    with key.open('w',newline='') as file:
        writer = csv.writer(file)
        digest = sha256(blind.read_bytes()).hexdigest()
        writer.writerow(['id','longitude','latitude','predicted_loss','district_generation','point_sample_sha256'])
        writer.writerows([identifier,lon,lat,label,manifest.get('generated_at',''),digest]
                         for identifier,lon,lat,label in records)
    key.chmod(0o600)
    print(f"{len(records)} separated blinded points; scope {manifest.get('mode')}, "
          f"paired share {manifest.get('paired_2018_2025_pct')}%")


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=Path('web/data/forest/district'))
    parser.add_argument('--sample',type=Path,default=Path('web/data/forest/district-validation-points.csv'))
    parser.add_argument('--key',type=Path,default=Path('docs/district-validation-key.csv'))
    parser.add_argument('--per-class',type=int,default=40)
    args=parser.parse_args()
    run(args.data,args.sample,args.key,args.per_class)
