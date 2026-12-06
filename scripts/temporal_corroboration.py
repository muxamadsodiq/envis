"""Bounded, version-linked temporal follow-up. Never edits the 2018–2025 district release."""
import argparse
from datetime import date,datetime,timezone
import hashlib
import html
import json
from pathlib import Path
import time
import warnings

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import transform_geom,transform_bounds
from shapely.geometry import box,mapping,shape

from scripts import monitor

YEARS=(2018,2025,2026)


def render_report(output):
    result=json.loads((output/'summary.json').read_text())
    reference=json.loads((output/'reference-overlap.json').read_text())
    original=json.loads((output/'original-composite-audit.json').read_text())
    fallback=output/'fallback-composite-audit.json'
    if fallback.exists():original['targets'].update(json.loads(fallback.read_text())['targets'])
    def number(value,digits=3):return 'Unavailable' if value is None else f'{value:.{digits}f}'
    rows=[];details=[]
    for target in result['targets']:
        identifier=target['id'];medians=target['samePixelMedianNdvi'];audit=original['targets'].get(identifier,{})
        rows.append(f'<tr><th>{identifier}</th><td>{target["originalCandidateAreaHa"]:.2f}</td>'
            f'<td>{target["paired2025to2026CoveragePercent"]:.1f}%</td><td>{target["threeSeasonCoveragePercent"]:.1f}% ({target["threeSeasonPixels"]:,} pixels)</td>'
            f'<td>{number(medians["2018"])} / {number(medians["2025"])} / {number(medians["2026"])}</td>'
            f'<td>{number(target["pairedMedianNdviChange2025to2026"])}</td>'
            f'<td>{target["rescreened2025DeclinePixels"]:,} / {target["threeSeasonPixels"]:,}</td>'
            f'<td>{target["retainedDeclinePixels2026"]:,} / {target["rescreened2025DeclinePixels"]:,}</td></tr>')
        season_lines=[]
        for season_record in target['seasons']:
            season_lines.append(f'<li>{season_record["year"]}: selected {", ".join(season_record["selectedDates"])}; '
                f'usable dates {", ".join(season_record["usedDates"]) or "none"}; '
                f'{season_record.get("pixelsWithTwoDates",0):,} candidate pixels have ≥2 clear dates; '
                f'{len(season_record["failures"])} recorded source failures.</li>')
        refs=reference['targets'][identifier]
        original_pair=audit.get('pairedNdviMedians',{})
        links=' · '.join(f'<a href="{a["path"]}">{a["path"]}</a>' for a in target['artifacts'])
        details.append(f'<section><h2>{identifier}</h2><ul>{"".join(season_lines)}</ul>'
            f'<p>Published 2018 model tree class: {refs["forest-2018.tif"]["treePercentOfValid"]:.1f}% of the polygon; '
            f'ESA WorldCover 2021 tree class: {refs["worldcover-2021.tif"]["treePercentOfValid"]:.1f}%. '
            'These are different-year mapped classifications, not field truth.</p>'
            f'<p>Original cached composite audit, paired NDVI medians 2018 / 2025: '
            f'{number(original_pair.get("2018"))} / {number(original_pair.get("2025"))}; '
            f'{audit.get("originalThresholdPixels",0):,}/{audit.get("pairedPixels",0):,} supported pixels meet the original 0.18 decline threshold.</p>'
            f'<p>Two-band scientific GeoTIFFs (seasonal NDVI and clear-date count): {links}</p></section>')
    selection=result['selection']
    page=f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>Bo‘stonliq temporal follow-up</title>
<style>body{{font:16px/1.55 system-ui,sans-serif;color:#172524;max-width:1300px;margin:32px auto;padding:0 24px}}h1{{font-size:30px}}h2{{font-size:21px;margin-top:32px}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{border:1px solid #cbd7d3;padding:10px;text-align:left;vertical-align:top}}th{{background:#edf3f0}}.note{{background:#fff4d5;padding:18px;border-left:4px solid #b88b23}}code{{overflow-wrap:anywhere}}a{{color:#145b51}}</style>
<h1>Bo‘stonliq: limited 2026 temporal follow-up</h1>
<p>Three large, separated 2025 endpoint candidates were selected before inspecting summer 2026 values. The original maps remain unchanged. This report supplies temporal evidence and identifies disagreements; it does not validate forest-loss accuracy or establish cause.</p>
<p class="note"><strong>No blanket confirmation:</strong> BOS-00001's apparent 2/2 persistence concerns only two re-screened pixels, not the 106.55 ha candidate. Only 23.5% of that polygon has support in all three seasons. The other two targets show higher 2026 NDVI and limited retained decline under this fixed sampling. All three original model tree masks disagree with the 2021 ESA tree map.</p>
<p>Bound district generation: <code>{html.escape(selection['districtGeneration'])}</code>. Candidate SHA-256: <code>{selection['candidateSha256']}</code>. Selection locked at {selection['lockedAt']}; imagery check completed at {result.get('completedAt','not completed')}.</p>
<p>Values compare July–August calibrated red/NIR median-reflectance composites on the same 10 m UTM grid. Each included pixel needs at least two distinct usable dates per relevant season. SCL classes 4–6 are accepted consistently across years. This mask and four-date sampling are stricter/different than the original publisher, so reproduction is measured rather than assumed.</p>
<table><thead><tr><th>Locked candidate</th><th>Original candidate ha</th><th>2025–2026 supported coverage</th><th>Three-season support</th><th>NDVI medians 2018 / 2025 / 2026 on three-season pixels</th><th>Median pixel NDVI 2026−2025 on paired pixels</th><th>New 2018→2025 decline≥0.18 / three-season pixels</th><th>Still ≥0.18 below 2018 in 2026 / new 2025 decline pixels</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<h2>Interpretation and limits</h2><ul>{''.join('<li>'+html.escape(line)+'</li>' for line in result['limitations'])}</ul>
<p>NDVI increase is not proof of forest regrowth; seasonal crops, moisture and other land-cover changes can produce it. Negative NDVI in BOS-00001 also exists in the original staged composites, so it is not introduced by a reversed band formula in this follow-up. The mapped tree/reference disagreement is a review flag. Different-year ESA classes alone do not establish the actual 2018 class or a cause.</p>
{''.join(details)}
<h2>Provenance and reproducibility</h2><p><a href="summary.json">Full scene-level results</a> · <a href="selection.geojson">Locked geographic selection</a> · <a href="reference-overlap.json">Exact raster-reference overlap</a> · <a href="original-composite-audit.json">Staged composite audit</a> · <a href="fallback-composite-audit.json">BOS-00003 fallback audit</a></p>
<p>Data catalog: <a href="https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a">Earth Search Sentinel-2 Collection 1 L2A</a>. Reference: <a href="https://doi.org/10.5281/zenodo.7254221">ESA WorldCover 2021 v200</a>. Source scene IDs, dates, explicit scale/offset calibration, failures, and output GeoTIFF hashes are recorded in the JSON files.</p>
<p>The independent 50-point high-resolution/field accuracy requirement remains pending. Nothing in this report identifies logging or any responsible party.</p></html>'''
    (output/'report.html').write_text(page)


def reflectance_composite(cube):
    cube=np.asarray(cube,dtype='float32')
    joint=np.all(np.isfinite(cube),axis=1)
    counts=joint.sum(axis=0).astype('uint8')
    masked=np.where(joint[:,None],cube,np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',RuntimeWarning)
        red,nir=np.nanmedian(masked,axis=0)
    valid=(counts>=2)&np.isfinite(red)&np.isfinite(nir)&(red>=0)&(nir>0)&(red+nir>.01)
    ndvi=np.full(red.shape,np.nan,dtype='float32')
    ndvi[valid]=(nir[valid]-red[valid])/(nir[valid]+red[valid])
    return ndvi,counts


def temporal_metrics(values,counts,inside):
    total=int(inside.sum())
    pair=inside.copy();common=inside.copy()
    for year in (2025,2026):pair&=(counts[year]>=2)&np.isfinite(values[year])
    for year in YEARS:common&=(counts[year]>=2)&np.isfinite(values[year])
    decline=common&((values[2018]-values[2025])>=.18)
    retained=decline&((values[2018]-values[2026])>=.18)
    denominator=int(decline.sum());joint=int(common.sum())
    return {'candidatePixelCentres':total,'paired2025to2026Pixels':int(pair.sum()),
        'paired2025to2026CoveragePercent':100*float(pair.sum())/total if total else 0,
        'threeSeasonPixels':joint,'threeSeasonCoveragePercent':100*joint/total if total else 0,
        'samePixelMedianNdvi':{str(year):float(np.median(values[year][common])) if joint else None for year in YEARS},
        'pairedMedianNdviChange2025to2026':float(np.median((values[2026]-values[2025])[pair])) if pair.any() else None,
        'rescreened2025DeclinePixels':denominator,'retainedDeclinePixels2026':int(retained.sum()),
        'retainedDeclinePercent':100*float(retained.sum())/denominator if denominator else None,
        'accuracyPercent':None,'presumedCause':'unknown',
        'status':'temporally_compared' if pair.any() else 'insufficient_common_observations'}


def lock_selection(candidates_path,manifest_path,output):
    raw=candidates_path.read_bytes();manifest_raw=manifest_path.read_bytes()
    candidates=json.loads(raw);manifest=json.loads(manifest_raw)
    ordered=sorted([f for f in candidates['features'] if f['properties'].get('year')==2025],
                   key=lambda f:(-f['properties']['area'],f['properties']['id']))
    selected=[];regions=[];skipped=[]
    for feature in ordered:
        projected=shape(transform_geom('EPSG:4326',monitor.CRS,feature['geometry']))
        west,south,east,north=projected.bounds
        if east-west>3000 or north-south>3000:
            skipped.append({'id':feature['properties']['id'],'reason':'bounding box exceeds 3 km per side'});continue
        region=box(west-30,south-30,east+30,north+30)
        if any(region.distance(other)<1000 for other in regions):
            skipped.append({'id':feature['properties']['id'],'reason':'less than 1 km between target bounding boxes'});continue
        selected.append(feature);regions.append(region)
        if len(selected)==3:break
    selection={'type':'FeatureCollection','features':selected,'selection':{
        'lockedAt':datetime.now(timezone.utc).isoformat(),'districtGeneration':manifest.get('generated_at'),
        'candidateSha256':hashlib.sha256(raw).hexdigest(),'manifestSha256':hashlib.sha256(manifest_raw).hexdigest(),
        'rule':'Original 2025 endpoint candidates, descending published area then ID; bounding box ≤3 km per side; ≥1 km between buffered boxes; first three eligible; selection locked before any 2026 query',
        'skippedBeforeThird':skipped}}
    output.mkdir(parents=True,exist_ok=True)
    path=output/'selection.geojson'
    if path.exists():
        previous=json.loads(path.read_text())
        if previous['selection']['candidateSha256']!=selection['selection']['candidateSha256']:
            raise ValueError('Existing locked selection belongs to another candidate release; use a new output directory')
        return previous
    path.write_text(json.dumps(selection,indent=2)+'\n')
    return selection


def selected_groups(items):
    groups=monitor.group_days(items,100)
    selected=[]
    for month in ('07','08'):
        eligible=[g for g in groups if monitor.day(g[0])[5:7]==month]
        eligible.sort(key=lambda g:(min(i['properties'].get('eo:cloud_cover',100) for i in g),monitor.day(g[0])))
        selected.extend(eligible[:2])
    return sorted(selected,key=lambda g:monitor.day(g[0]))


def season(year,bounds,grid,inside,deadline):
    height,width=inside.shape
    record={'year':year,'queryStartDate':f'{year}-07-01','queryEndDate':f'{year}-08-31',
            'sourceCollection':'sentinel-2-c1-l2a','selectedDates':[],'usedDates':[],'scenes':[],
            'failures':[],'selectionPolicy':'Two dates with lowest scene cloud metadata per month, maximum four distinct dates; no result-driven target substitution'}
    empty=np.full(inside.shape,np.nan,dtype='float32')
    if time.monotonic()>=deadline:
        record['status']='time_budget_exhausted';return empty,np.zeros(inside.shape,dtype='uint8'),record
    try:
        items=monitor.catalogue(date(year,7,1),date(year,8,31),bounds=bounds,cloud_max=None)
        groups=selected_groups(items)
    except (ValueError,KeyError,monitor.requests.RequestException) as error:
        record.update(status='catalogue_unavailable',errorType=type(error).__name__)
        return empty,np.zeros(inside.shape,dtype='uint8'),record
    record['catalogueScenes']=len(items);record['selectedDates']=[monitor.day(g[0]) for g in groups]
    layers=[]
    for group in groups:
        if time.monotonic()>=deadline:
            record['failures'].append({'date':monitor.day(group[0]),'reason':'time_budget_exhausted'});continue
        mosaic=np.full((2,height,width),np.nan,dtype='float32');used=[]
        for item in group[:3]:
            assets=item['assets']
            provenance={'id':item['id'],'date':monitor.day(item),'sceneCloudPercent':item['properties'].get('eo:cloud_cover')}
            try:
                scl=monitor.window(assets['scl'],monitor.CRS,grid,height,width,'scl')
                clear=inside&np.isin(scl,[4,5,6])&~np.isfinite(mosaic[0])
                if not clear.any():
                    record['scenes'].append({**provenance,'usableCandidatePixels':0});continue
                if time.monotonic()>=deadline:raise TimeoutError('time budget')
                for band in ('red','nir'):
                    metadata=assets[band].get('raster:bands',[])
                    if not metadata or not all(key in metadata[0] for key in ('scale','offset')):
                        raise ValueError('Explicit surface-reflectance calibration metadata required')
                red=monitor.window(assets['red'],monitor.CRS,grid,height,width,'red')
                if time.monotonic()>=deadline:raise TimeoutError('time budget')
                nir=monitor.window(assets['nir'],monitor.CRS,grid,height,width,'nir')
                good=clear&np.isfinite(red)&np.isfinite(nir)&(red>=0)&(nir>0)&(red+nir>.01)
                mosaic[0,good]=red[good];mosaic[1,good]=nir[good]
                record['scenes'].append({**provenance,'usableCandidatePixels':int(good.sum()),
                    'calibration':{band:assets[band]['raster:bands'][0] for band in ('red','nir')}})
                if good.any():used.append(item['id'])
            except (OSError,ValueError,KeyError,rasterio.errors.RasterioError) as error:
                record['failures'].append({**provenance,'errorType':type(error).__name__})
        if used:
            layers.append(mosaic);record['usedDates'].append(monitor.day(group[0]))
        print(year,monitor.day(group[0]),'usable pixels',int(np.isfinite(mosaic[0]).sum()),flush=True)
    if not layers:
        record['status']='insufficient_clear_observations';return empty,np.zeros(inside.shape,dtype='uint8'),record
    ndvi,counts=reflectance_composite(np.stack(layers))
    record.update(status='composited' if np.isfinite(ndvi).any() else 'insufficient_clear_observations',
                  pixelsWithTwoDates=int((inside&(counts>=2)).sum()))
    return ndvi,counts,record


def run(args):
    if args.render_only:
        render_report(args.output);return
    selection=lock_selection(args.candidates,args.manifest,args.output)
    if args.select_only:
        print(json.dumps(selection['selection'],indent=2));print([f['properties'] for f in selection['features']]);return
    monitor.RASTER_CACHE=args.output/'raster-cache'
    deadline=time.monotonic()+args.time_budget_seconds
    result={'checkedAt':datetime.now(timezone.utc).isoformat(),'selection':selection['selection'],
        'selectionSha256':hashlib.sha256((args.output/'selection.geojson').read_bytes()).hexdigest(),
        'evidenceType':'limited_target_temporal_corroboration','targets':[],
        'method':{'years':YEARS,'season':'July–August','gridMetres':10,'crs':monitor.CRS,
                  'minimumDistinctClearDatesPerPixel':2,'clearSclClasses':[4,5,6],
                  'composite':'Median calibrated red/NIR surface reflectance per pixel, then NDVI',
                  'exploratoryDeclineThreshold':.18},
        'limitations':['Purposive area-first sample of three separated 2025 candidates, not representative sampling or independent validation.',
            'Same-sensor temporal follow-up is not the pending independent 50-point high-resolution/field accuracy assessment.',
            'The initial maps remain 2018–2025. Candidate IDs and areas refer only to the bound release; no map cause or year was changed.',
            'Cloud, snow, terrain shadow, phenology, agriculture, moisture and radiometric differences can affect NDVI. Cause remains unknown.',
            'SCL is native 20 m resampled nearest-neighbour to 10 m; cloud-edge errors remain possible. Classes4–6 are stricter than the original map mask.',
            'Only four metadata-ranked dates per year are attempted. Missing or failed reads and unsupported pixels remain explicit; no target is replaced.',
            'Retained-decline fractions are descriptive percentages within rescreened supported pixels, not classification accuracy, confirmed loss area or burn severity.']}
    for feature in selection['features']:
        p=feature['properties'];geometry=shape(transform_geom('EPSG:4326',monitor.CRS,feature['geometry']))
        west,south,east,north=geometry.bounds
        west=np.floor((west-30)/10)*10;south=np.floor((south-30)/10)*10
        east=np.ceil((east+30)/10)*10;north=np.ceil((north+30)/10)*10
        width,height=int(round((east-west)/10)),int(round((north-south)/10))
        grid=from_origin(west,north,10,10)
        inside=geometry_mask([mapping(geometry)],(height,width),grid,invert=True)
        bounds=transform_bounds(monitor.CRS,'EPSG:4326',west,south,east,north)
        values={};counts={};seasons=[];artifacts=[]
        for year in YEARS:
            values[year],counts[year],metadata=season(year,bounds,grid,inside,deadline)
            seasons.append(metadata)
            filename=f'{p["id"]}-{year}.tif'
            with rasterio.open(args.output/filename,'w',driver='GTiff',crs=monitor.CRS,transform=grid,
                    width=width,height=height,count=2,dtype='float32',nodata=np.nan,compress='deflate') as out:
                out.write(values[year],1);out.write(np.where(inside,counts[year],np.nan).astype('float32'),2)
                out.set_band_description(1,'Seasonal NDVI; at least two distinct clear dates')
                out.set_band_description(2,'Distinct clear-date count within candidate polygon')
            artifacts.append({'path':filename,'sha256':hashlib.sha256((args.output/filename).read_bytes()).hexdigest()})
        target={'id':p['id'],'originalYear':p['year'],'originalCandidateAreaHa':p['area'],'geometry':feature['geometry'],
                'bounds':bounds,'seasons':seasons,'artifacts':artifacts,**temporal_metrics(values,counts,inside)}
        result['targets'].append(target)
        (args.output/'summary.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
        print(p['id'],json.dumps({key:target[key] for key in ('status','threeSeasonCoveragePercent','retainedDeclinePercent')}),flush=True)
    result['completedAt']=datetime.now(timezone.utc).isoformat()
    (args.output/'summary.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidates',type=Path,default=Path('web/data/forest/district/loss.geojson'))
    parser.add_argument('--manifest',type=Path,default=Path('web/data/forest/district/manifest.json'))
    parser.add_argument('--output',type=Path,default=Path('run/temporal-corroboration/2026-12-06'))
    parser.add_argument('--time-budget-seconds',type=int,default=900)
    parser.add_argument('--select-only',action='store_true')
    parser.add_argument('--render-only',action='store_true',help='Render the completed report and separate audits without fetching imagery')
    run(parser.parse_args())
