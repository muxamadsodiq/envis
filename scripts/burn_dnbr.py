"""Read one calibrated 2018/2025 block at a time; write separate corroboration only."""
import argparse
from collections import Counter, defaultdict
from datetime import date,timedelta
import hashlib
import json
from pathlib import Path
import numpy as np
from rasterio.features import geometry_mask
from rasterio.transform import Affine
from rasterio.warp import transform_geom
from shapely.geometry import box,mapping,shape
from shapely.ops import unary_union

CRS='EPSG:32642'


def paired_dnbr(before,after,before_counts,after_counts):
    def nbr(bands):
        nir,swir=bands[[1,3]].astype('float32')
        valid=(nir>=0)&(swir>=0)&((nir+swir)>0)
        result=np.full(nir.shape,np.nan,dtype='float32')
        np.divide(nir-swir,nir+swir,out=result,where=valid)
        return result
    result=nbr(before)-nbr(after)
    result[(before_counts<2)|(after_counts<2)]=np.nan
    return result


def run(args):
    evidence=json.loads(args.evidence.read_text())
    raw=args.candidates.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=evidence['candidateSha256']:
        raise ValueError('Candidate version changed; recompute overlap before dNBR')
    candidates=json.loads(raw)
    cells={cell['properties']['id']:cell for cell in json.loads(args.cells.read_text())['features']}
    geometries={f['properties']['id']:shape(transform_geom('EPSG:4326',CRS,f['geometry']))
                for f in candidates['features'] if evidence['candidates'][f['properties']['id']]['burnIds']}
    burn_geometries={key:shape(transform_geom('EPSG:4326',CRS,cell['geometry'])) for key,cell in cells.items()}
    full_overlaps={key:geometry.intersection(unary_union([burn_geometries[i] for i in evidence['candidates'][key]['burnIds']]))
                   for key,geometry in geometries.items()}
    samples=defaultdict(list); endpoint_samples=defaultdict(list); denominators=Counter(); sources=defaultdict(list)
    invalid_blocks=[]
    for before_path in sorted(args.cache.glob('*-2018.npz')):
        after_path=before_path.with_name(before_path.name.replace('-2018.npz','-2025.npz'))
        if not after_path.is_file():continue
        with np.load(before_path,allow_pickle=False) as before,np.load(after_path,allow_pickle=False) as after:
            grid=Affine(*before['transform']); height,width=before['counts'].shape
            bounds=box(grid.c,grid.f+grid.e*height,grid.c+grid.a*width,grid.f)
            keys=[key for key,geometry in full_overlaps.items() if geometry.intersects(bounds)]
            if not keys:continue
            if (not np.array_equal(before['transform'],after['transform'])
                    or not np.array_equal(before['inside'],after['inside'])):
                invalid_blocks.append(before_path.name);continue
            source_pairs=[json.loads(frame['sources'].item()) for frame in (before,after)]
            if any(not entries or any(not s.get('boa_calibration') for s in entries) for entries in source_pairs):
                invalid_blocks.append(before_path.name);continue
            latest_before=max(date.fromisoformat(s['date']) for s in source_pairs[0])
            earliest_after=min(date.fromisoformat(s['date']) for s in source_pairs[1])
            if latest_before.year!=2018 or earliest_after.year!=2025:
                invalid_blocks.append(before_path.name);continue
            delta=paired_dnbr(before['bands'],after['bands'],before['counts'],after['counts'])
            delta[~before['inside']]=np.nan
            fingerprints={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (before_path,after_path)}
            for key in keys:
                all_mask=geometry_mask([mapping(full_overlaps[key])],delta.shape,grid,invert=True)
                denominators[key]+=int(all_mask.sum())
                raw_selected=all_mask&np.isfinite(delta)
                if raw_selected.any():
                    endpoint_samples[key].append(delta[raw_selected])
                sources[key].append({'block':before_path.stem[:-5], 'sha256':fingerprints,
                    'beforeSourceDates':sorted({s['date'] for s in source_pairs[0]}),
                    'afterSourceDates':sorted({s['date'] for s in source_pairs[1]}),
                    'beforeSceneIds':[s['id'] for s in source_pairs[0]],'afterSceneIds':[s['id'] for s in source_pairs[1]]})
                compatible=[]
                for identifier in evidence['candidates'][key]['burnIds']:
                    props=cells[identifier]['properties']; uncertainty=props.get('uncertaintyDays')
                    if uncertainty is None:continue
                    day=date.fromisoformat(props['date'])
                    if latest_before<day-timedelta(days=uncertainty) and day+timedelta(days=uncertainty)<earliest_after:
                        compatible.append(burn_geometries[identifier])
                if not compatible:continue
                joint=geometries[key].intersection(unary_union(compatible))
                selected=geometry_mask([mapping(joint)],delta.shape,grid,invert=True)&np.isfinite(delta)
                if selected.any():
                    samples[key].append(delta[selected])
        print(f'Checked {before_path.name}: {len(keys)} overlapping candidates',flush=True)
    for key in geometries:
        record=evidence['candidates'][key]
        values=np.concatenate(samples[key]) if samples[key] else np.array([])
        endpoint_values=np.concatenate(endpoint_samples[key]) if endpoint_samples[key] else np.array([])
        valid=int(values.size); coverage=valid/denominators[key] if denominators[key] else 0
        dnbr={'medianDnbr':float(np.median(values)) if valid else None,'validPixels':valid,
            'endpointMedianDnbr':float(np.median(endpoint_values)) if endpoint_values.size else None,
            'endpointValidPixels':int(endpoint_values.size),
            'overlapPixelCentres':denominators[key],'coverageFraction':coverage,'compatible':bool(valid),
            'period':[2018,2025],'gridMetres':10,'nativeSwir2Metres':20,
            'method':'Median pixelwise NBR2018 − NBR2025 inside candidate ∩ same-year MODIS cell; ≥2 clear dates per endpoint; burn date ± reported uncertainty bracketed by all contributing scene dates',
            'sources':sources[key]}
        record['dnbr']=dnbr
        if valid>=10 and coverage>=.5 and dnbr['medianDnbr']>=.18:
            record.update(state='corroborated',presumedCause='possible fire',
                reason='Same-year MCD64A1 overlap and compatible endpoint dNBR ≥0.18; exploratory, not attribution')
        else:
            record['reason']='MODIS overlap exists; compatible dNBR coverage or exploratory threshold is insufficient'
    evidence['counts']=dict(Counter(r['state'] for r in evidence['candidates'].values()))
    evidence['dnbrInvalidBlocks']=invalid_blocks
    evidence['limitations']=[line for line in evidence['limitations'] if not line.startswith('No compatible dNBR')]
    evidence['limitations'] += ['dNBR is a seven-year July–August endpoint difference, not immediate pre/post-fire imagery or burn severity. Other changes may explain it.',
        'The dNBR ≥0.18, ≥10 valid pixel centres, and ≥50% overlap-centre coverage gates are exploratory, not locally validated thresholds.',
        'B12 is native 20 m resampled to a 10 m grid. Counts are not independent 10 m measurements.',
        'Temporal screening uses the reported burn-date uncertainty as a margin, not a calibrated confidence interval.']
    args.output.write_text(json.dumps(evidence,indent=2)+'\n')
    print(json.dumps(evidence['counts']))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('evidence','candidates','cells','cache','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    run(parser.parse_args())
