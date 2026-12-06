"""Compare a loss-year raster with Hansen and score independent reviewed points."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
import json
from math import ceil, floor
from pathlib import Path

import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.windows import Window, from_bounds


HANSEN = 'https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/'


def metrics(tp, fp, fn, tn):
    def ratio(a,b):
        return round(a/b,4) if b else None
    return {'n':tp+fp+fn+tn,'tp':tp,'fp':fp,'fn':fn,'tn':tn,'precision':ratio(tp,tp+fp),
            'recall':ratio(tp,tp+fn),'f1':ratio(2*tp,2*tp+fp+fn)}


def counts(reference,prediction):
    return np.asarray([np.count_nonzero((reference==a)&(prediction==b))
                       for a,b in [(1,1),(0,1),(1,0),(0,0)]],dtype='int64')


def crosscheck(path, cache):
    with rasterio.open(path) as raster:
        dated=raster.read(1,masked=True)
        valid=~np.ma.getmaskarray(dated)
        predicted=np.where(valid,np.asarray(dated)>0,-1).astype('float32')
        boundary=transform_bounds(raster.crs,'EPSG:4326',*raster.bounds)
        src_crs,src_transform=raster.crs,raster.transform
    left,bottom,right,top=boundary
    files=[f'Hansen_GFC-2025-v1.13_lossyear_{lat:02}N_{lon:03}E.tif'
           for lat in range(floor(bottom/10)*10+10,ceil(top/10)*10+1,10)
           for lon in range(floor(left/10)*10,ceil(right/10)*10,10)]
    comparison=np.zeros(4,dtype='int64')
    for name in files:
        address=cache/name if cache and (cache/name).is_file() else HANSEN+name
        with rasterio.open(address) as ref:
            region=transform_bounds('EPSG:4326',ref.crs,*boundary)
            window=from_bounds(*region,ref.transform).round_offsets().round_lengths()
            window=window.intersection(Window(0,0,ref.width,ref.height))
            actual=ref.read(1,window=window)
            proportion=np.full(actual.shape,-1,dtype='float32')
            coverage=np.zeros(actual.shape,dtype='float32')
            common={'src_crs':src_crs,'src_transform':src_transform,'dst_crs':ref.crs,
                    'dst_transform':ref.window_transform(window),'resampling':Resampling.average}
            reproject(predicted,proportion,src_nodata=-1,dst_nodata=-1,**common)
            reproject(valid.astype('float32'),coverage,**common)
            comparable=(coverage>=0.98)&(actual<=25)&(proportion>=0)
            comparison+=counts(actual[comparable]>=19,proportion[comparable]>=0.5)
    return {**metrics(*map(int,comparison)),'sources':[HANSEN+name for name in files],
            'method':'2019–2025 Hansen loss and at least half of the comparable reference cell flagged as a candidate',
            'interpretation':'Product agreement on paired coverage'}


def review_coordinates(row):
    pair = Decimal(row['longitude']), Decimal(row['latitude'])
    if any(not value.is_finite() or not -limit <= value <= limit
           for value, limit in zip(pair, (180, 90))):
        raise ValueError('Invalid review coordinates')
    return pair


def manual(reference_csv,key_csv):
    with reference_csv.open(newline='') as file:
        rows=list(csv.DictReader(file))
    with key_csv.open(newline='') as file:
        key = csv.DictReader(file)
        if not {'id', 'longitude', 'latitude', 'predicted_loss'} <= set(key.fieldnames or []):
            raise ValueError('Regenerate the prediction key from the matching archived rasters to bind coordinates.')
        truth = {r['id']: (review_coordinates(r), r['predicted_loss']) for r in key}
    reviewed={}
    points=set()
    for row in rows:
        identifier=row['id']
        if (row['reference_loss'] not in ('0','1') or not row['image_source'].strip()
            or not row['image_dates'].strip()):
            continue
        try:
            coordinate = review_coordinates(row)
            original, prediction = truth[identifier]
            if coordinate != original or prediction not in ('0', '1'):
                raise ValueError('Review point does not match its prediction key')
        except (InvalidOperation, KeyError, TypeError, ValueError) as error:
            raise ValueError(f'The reviewed coordinates or prediction key do not match for {identifier}.') from error
        if identifier in reviewed or coordinate in points:
            continue
        reviewed[identifier]=row['reference_loss']
        points.add(coordinate)
    if len(reviewed)<50 or len(set(reviewed.values()))<2:
        return {'status':'pending','reviewed':len(reviewed),'minimum':50}
    reference=np.asarray([int(value) for value in reviewed.values()])
    predictions=np.asarray([int(truth[key][1]) for key in reviewed])
    return {'status':'reviewed','reviewed':len(reviewed),
            'interpretation':'Sample metrics for candidate-balanced review points',
            **metrics(*map(int,counts(reference,predictions)))}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(required=True,dest='type')
    product=commands.add_parser('hansen')
    product.add_argument('loss_raster',type=Path)
    product.add_argument('--cache',type=Path)
    reviewed=commands.add_parser('manual')
    reviewed.add_argument('reference_csv',type=Path)
    reviewed.add_argument('prediction_key',type=Path)
    args=parser.parse_args()
    result=(crosscheck(args.loss_raster,args.cache) if args.type=='hansen'
            else manual(args.reference_csv,args.prediction_key))
    print(json.dumps(result,indent=2))
