"""Read only fixed candidate-overlapping original blocks; no source or map changes."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from rasterio.features import geometry_mask
from rasterio.transform import Affine
from rasterio.warp import transform_geom
from shapely.geometry import shape


def run(args):
    selection=json.loads(args.selection.read_text())
    result={'selection':selection['selection'],'bandOrder':['B04','B08','B11','B12','B03','B02'],
        'formula':'NDVI=(bands[1]-bands[0])/(bands[1]+bands[0]); arrays are scaled reflectance ×10000',
        'targets':{}}
    for feature in selection['features']:
        if args.candidate_id and feature['properties']['id']!=args.candidate_id:continue
        geometry=transform_geom('EPSG:4326','EPSG:32642',feature['geometry'])
        polygon=shape(geometry);west,south,east,north=polygon.bounds
        keys=[(x,y) for x in range(int(np.floor(west/7680))*7680,int(np.floor(east/7680))*7680+1,7680)
                    for y in range(int(np.floor(south/7680))*7680,int(np.floor(north/7680))*7680+1,7680)]
        if len(keys)>4:raise ValueError('Audit bound exceeded: more than four blocks per target')
        values={2018:[],2025:[]};seasons={2018:[],2025:[]};common_values={2018:[],2025:[]}
        for x,y in keys:
            pair={};valids={}
            for year in (2018,2025):
                path=args.cache/f'{x}_{y}-{year}.npz'
                if not path.is_file():continue
                with np.load(path,allow_pickle=False) as saved:
                    grid=Affine(*saved['transform']);counts=saved['counts'];inside=saved['inside']
                    selected=geometry_mask([geometry],counts.shape,grid,invert=True)&inside
                    bands=saved['bands'];red,nir=bands[[0,1]].astype('float32')
                    valid=selected&(counts>=2)&(red!=-32768)&(nir!=-32768)&(red>=0)&(nir>0)&(red+nir>100)
                    ndvi=np.full(counts.shape,np.nan,dtype='float32');ndvi[valid]=(nir[valid]-red[valid])/(nir[valid]+red[valid])
                    values[year].append(ndvi[valid]);pair[year]=ndvi;valids[year]=valid
                    sources=json.loads(saved['sources'].item())
                    seasons[year].append({'block':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                        'candidatePixels':int(selected.sum()),'validPixels':int(valid.sum()),
                        'medianRedReflectance':float(np.median(red[valid]/10000)) if valid.any() else None,
                        'medianNirReflectance':float(np.median(nir[valid]/10000)) if valid.any() else None,
                        'sourceDates':sorted({s['date'] for s in sources}),'sources':sources})
            if len(pair)==2:
                common=valids[2018]&valids[2025]
                for year in pair:common_values[year].append(pair[year][common])
        record={'seasons':seasons,'ndviMedians':{},'pairedNdviMedians':{}}
        for year in values:
            a=np.concatenate(values[year]) if values[year] else np.array([])
            c=np.concatenate(common_values[year]) if common_values[year] else np.array([])
            record['ndviMedians'][year]=float(np.median(a)) if len(a) else None
            record['pairedNdviMedians'][year]=float(np.median(c)) if len(c) else None
        if common_values[2018]:
            before=np.concatenate(common_values[2018]);after=np.concatenate(common_values[2025])
            record.update(pairedPixels=int(before.size),originalThresholdPixels=int(((before-after)>=.18).sum()),
                          medianOriginalDecline=float(np.median(before-after)) if before.size else None)
        result['targets'][feature['properties']['id']]=record
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:{k:v for k,v in record.items() if k!='seasons'} for key,record in result['targets'].items()},indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('selection','cache','output'):p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--candidate-id',help='Audit only this already locked candidate, without selecting a replacement')
    run(p.parse_args())
