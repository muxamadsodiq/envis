"""Create a blinded, archived Landsat review kit using bounded native COG windows.
No reference labels or accuracy estimates are produced. No publisher files are read.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime, timezone
import hashlib
import html
import json
import math
from pathlib import Path
import threading
from urllib.parse import urlsplit, urlunsplit, parse_qs

import numpy as np
from PIL import Image, ImageDraw
import rasterio
from rasterio.windows import Window
from rasterio.warp import transform
import requests
from shapely.geometry import Point, shape

BANDS=('blue','green','red','nir08','qa_pixel','qa_radsat','qa_aerosol')
SIDE=31
QA_SOURCE='https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands'
SCALE_SOURCE='https://www.usgs.gov/faqs/how-do-i-use-a-scale-factor-landsat-level-2-science-products'


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()

def quality_mask(pixel,saturation,aerosol):
    """Keep water; reject flagged contamination, medium+ confidence, high aerosol.
    QA zero is a real value, never interpreted through a dataset nodata mask.
    """
    clear=((pixel & 63)==0)&(saturation==0)&(((aerosol>>6)&3)!=3)
    for offset in (8,10,12,14):clear&=((pixel>>offset)&3)<2
    return clear


def select_scenes(point,features,year):
    geom=Point(float(point['longitude']),float(point['latitude']))
    eligible=[f for f in features if f['properties'].get('landsat:collection_category')=='T1' and shape(f['geometry']).covers(geom)]
    selected=[]
    for month in (7,8):
        pool=[f for f in eligible if f['properties']['datetime'].startswith(f'{year}-{month:02d}')]
        if pool:selected.append(min(pool,key=lambda f:(f['properties'].get('eo:cloud_cover',100),f['properties']['datetime'],f['id'])))
    return selected


def quality_ready(records):
    return all(any(r.get('year')==year and r.get('month')==month and r.get('status')=='available'
                   and r.get('centralNineClear') and r.get('chipClearPercent',0)>=80 for r in records)
               for year in (2018,2025) for month in (7,8))


def thumbnail(cube,valid,point_xy,path):
    images=[]
    for indexes in ((2,1,0),(3,2,1)):
        # Fixed 0–0.35 reflectance display range, gamma 1/1.8, identical dates/years.
        rgb=np.moveaxis(np.clip(cube[list(indexes)]/.35,0,1)**(1/1.8),0,-1)
        pixels=(rgb*255).astype('uint8');pixels[~valid]=[100,100,100]
        img=Image.fromarray(pixels).resize((248,248),Image.Resampling.NEAREST)
        draw=ImageDraw.Draw(img);x,y=(point_xy[0]*8,point_xy[1]*8)
        # Crosshair has an open center to avoid hiding the precise reference pixel.
        for color,width in [('black',3),('yellow',1)]:
            for line in ((x-12,y,x-5,y),(x+5,y,x+12,y),(x,y-12,x,y-5),(x,y+5,x,y+12)):draw.line(line,fill=color,width=width)
        images.append(img)
    out=Image.new('RGB',(504,271),'white');out.paste(images[0],(0,23));out.paste(images[1],(256,23))
    draw=ImageDraw.Draw(out);draw.text((5,5),'RGB | native 30 m',fill='black');draw.text((261,5),'NIR / red / green',fill='black');out.save(path,optimize=True)


def write_report(output,result):
    intro=f'''<h1>Blinded Landsat reference review kit</h1><p>80 exact archived points; two actual acquisition dates per year, July and August 2018 / 2025. These panels support independent-sensor human inspection. <strong>No reference labels, accuracy score or cause has been assigned.</strong> Landsat multispectral pixels are 30 m (0.09 ha); the smallest 0.1 ha mapped changes are not reliably resolvable.</p><p>Archived district generation: <code>{html.escape(result['districtGeneration'])}</code><br>Point CSV SHA-256: <code>{result['pointSampleSha256']}</code><br>Checked: {result['checkedAt']}. Observation dates appear on each panel.</p><p>Yellow open crosshair is the exact point, without snapping its coordinates. Each panel spans 930 × 930 m (31 × 31 native pixels); nearest-neighbour enlargement adds no detail. Gray pixels fail the fixed QA/radiometric rules. RGB and NIR/red/green use identical 0–0.35 reflectance stretch and gamma 1/1.8; brightness is not a label. Scene-wide cloud percentages are metadata, not point cloud measurements.</p><p><strong>{result['counts']['qualityReady']} / 80 points meet the predeclared imagery-quality screen</strong>: all nine central pixels clear and ≥80% of the chip clear on both July and August dates in both years. This is only a human-review queue, not a high-confidence ground-truth subset. Water and valid non-tree observations are retained. Missing/failed observations remain unresolved, never “no loss”.</p><p>For defensible human labels, independently establish baseline tree cover and the endpoint state, require coherent multi-pixel evidence across both dates in each year, and record uncertain for mixed pixels, shadows, unresolved change size or disagreement. A quality-selected subset changes inclusion probabilities: do not use it as an unbiased district accuracy estimate. The original high-resolution/field validation requirement remains pending.</p><p><a href="manifest.json">Frozen provenance and QA</a> · <a href="blinded-points.csv">Unlabelled point CSV</a> · <a href="review-labels.csv">Blank reviewer worksheet</a> · <a href="{QA_SOURCE}">USGS QA documentation</a> · <a href="{SCALE_SOURCE}">USGS reflectance scaling</a></p>'''
    sections=[]
    for p in result['points']:
        cards=[]
        for rec in sorted(p['observations'],key=lambda r:(r['year'],r['month'])):
            if rec['status']!='available':cards.append(f'<article><h3>{rec["year"]}-{rec["month"]:02d}</h3><p>Unavailable: {html.escape(rec["reason"])}</p></article>');continue
            cards.append(f'<article><h3>{rec["date"]}</h3><img loading="lazy" src="{rec["thumbnail"]}" alt="Dated RGB and NIR composite at {p["id"]}"><p>{rec["chipClearPercent"]:.1f}% chip QA/radiometric support; central 3 × 3: {rec["centralNineClearPixels"]}/9. Scene cloud metadata: {rec["sceneCloudMetadataPercent"]}%.<br><code>{rec["sceneId"]}</code><br><a href="{rec["chip"]}">Native 7-band DN and QA GeoTIFF</a> · <a href="{rec["itemUrl"]}">Public source item</a></p></article>')
        sections.append(f'<section id="{p["id"]}"><h2>{p["id"]} · {p["longitude"]}, {p["latitude"]}</h2><p>Imagery quality: {"ready for human review" if p["qualityReady"] else "insufficient under fixed screen"}. Reference label: unassigned.</p><div class="cards">{"".join(cards)}</div></section>')
    style='<style>body{font:16px/1.5 system-ui,sans-serif;max-width:1150px;margin:24px auto;padding:0 16px;color:#172524}code{overflow-wrap:anywhere;font-size:12px}.cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}article{border:1px solid #cbd7d3;padding:10px}article p{font-size:12px}img{width:100%;max-width:504px;height:auto;image-rendering:pixelated}section{border-top:2px solid #728b80;margin-top:30px;break-inside:avoid}h3{margin:0 0 8px}a{color:#125b58}@media(max-width:700px){.cards{grid-template-columns:1fr}}@media print{section{break-before:page}body{font-size:12px}nav{display:none}}</style>'
    head='<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Blinded Landsat review kit</title>'+style
    nav='<nav><p>Review in groups of ten: '+' · '.join(f'<a href="batch-{i+1:02d}.html">{i*10+1}–{min(80,(i+1)*10)}</a>' for i in range(8))+'</p></nav>'
    (output/'index.html').write_text(head+intro+nav+''.join(sections)+'</html>')
    for i in range(8):(output/f'batch-{i+1:02d}.html').write_text(head+intro+nav+''.join(sections[i*10:(i+1)*10])+'</html>')


def build(work,output,workers):
    output.mkdir(parents=True,exist_ok=True);(output/'chips').mkdir(exist_ok=True);(output/'thumbnails').mkdir(exist_ok=True)
    raw=(work/'blinded-points.csv').read_bytes();rows=list(csv.DictReader(raw.decode().splitlines()))
    if len(rows)!=80 or len({r['id'] for r in rows})!=80:raise ValueError('Expected exactly 80 unique blinded points')
    if any(r.get('reference_loss') for r in rows):raise ValueError('Input already contains labels; refusing blinded kit')
    manifest=json.loads((work/'source-manifest.json').read_text());catalogs={y:json.loads((work/f'catalog-{y}.json').read_text()) for y in (2018,2025)}
    if any(any(link['rel']=='next' for link in c['links']) for c in catalogs.values()):raise ValueError('Catalog pagination incomplete')
    groups={};points=[];selection=[]
    for row in rows:
        point={'id':row['id'],'longitude':float(row['longitude']),'latitude':float(row['latitude']),'observations':[],'referenceLabel':None};points.append(point)
        for year in (2018,2025):
            selected=select_scenes(row,catalogs[year]['features'],year)
            for month in (7,8):
                item=next((f for f in selected if int(f['properties']['datetime'][5:7])==month),None)
                if item is None:point['observations'].append({'year':year,'month':month,'status':'unavailable','reason':'No covering Tier-1 scene in frozen monthly catalog'});continue
                groups.setdefault(item['id'],{'item':item,'points':[]})['points'].append(point)
                selection.append({'point':row['id'],'year':year,'month':month,'sceneId':item['id']})
    locked={'pointSampleSha256':hashlib.sha256(raw).hexdigest(),'districtGeneration':manifest['generated_at'],'rule':'One covering Landsat-8 C2 Tier-1 scene per July/August/year, minimum scene-wide cloud metadata then date then ID; no pixel values or model predictions used, no replacement on failure.','selections':selection}
    lockpath=work/'selection.json'
    if lockpath.exists() and json.loads(lockpath.read_text())!=locked:raise ValueError('Selection differs from frozen plan')
    lockpath.write_text(json.dumps(locked,indent=2));(output/'blinded-points.csv').write_bytes(raw)
    print('Frozen',len(selection),'point/date windows from',len(groups),'scenes',flush=True)
    # Public anonymous container SAS is used only in memory; never written to artifacts/logs.
    example=next(iter(groups.values()))['item']['assets']['red']['href']
    response=requests.get('https://planetarycomputer.microsoft.com/api/sas/v1/sign',params={'href':example},timeout=30);response.raise_for_status()
    signed=urlsplit(response.json()['href']);query=parse_qs(signed.query)
    if query.get('sr')!=['c']:raise ValueError('Expected public container-scoped SAS')
    lock=threading.Lock();grid_origin=[None];completed=[0]
    def scene_job(group):
        item=group['item'];datasets={};records=[]
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.TIF',GDAL_HTTP_TIMEOUT=20,GDAL_HTTP_MAX_RETRY=1,GDAL_CACHEMAX=32*1024*1024):
                for band in BANDS:
                    part=urlsplit(item['assets'][band]['href'])
                    if part.netloc!=signed.netloc or not part.path.startswith('/landsat-c2/'):raise ValueError('Unexpected COG storage container')
                    datasets[band]=rasterio.open(urlunsplit((part.scheme,part.netloc,part.path,signed.query,'')))
                ds=datasets['red']
                if ds.crs.to_epsg()!=32642 or tuple(ds.res)!=(30.,30.):raise ValueError('Source is not expected native 30 m UTM42 grid')
                origin=(round(ds.transform.c%30,6),round(ds.transform.f%30,6))
                with lock:
                    if grid_origin[0] is None:grid_origin[0]=origin
                    if origin!=grid_origin[0]:raise ValueError('Source native grids differ; no resampling performed')
                for band,source in datasets.items():
                    if source.crs!=ds.crs or source.transform!=ds.transform or source.shape!=ds.shape:raise ValueError('Source bands misaligned')
                for point in group['points']:
                    date=item['properties']['datetime'][:10];year=int(date[:4]);month=int(date[5:7]);base=f'{point["id"]}-{date}'
                    rec={'year':year,'month':month,'date':date,'sceneId':item['id'],'itemUrl':f'https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2/items/{item["id"]}',
                         'sceneCloudMetadataPercent':item['properties'].get('eo:cloud_cover'),'status':'available'}
                    try:
                        x,y=transform('EPSG:4326',ds.crs,[point['longitude']],[point['latitude']]);row,col=ds.index(x[0],y[0]);window=Window(col-15,row-15,SIDE,SIDE);affine=ds.window_transform(window)
                        if window.col_off<0 or window.row_off<0 or window.col_off+SIDE>ds.width or window.row_off+SIDE>ds.height:raise ValueError('Requested chip extends outside source raster')
                        target=output/'chips'/f'{base}.tif'
                        if target.exists():
                            with rasterio.open(target) as cached:
                                if cached.tags().get('scene_id')!=item['id'] or cached.transform!=affine:raise ValueError('Cached chip provenance mismatch')
                                raw_chip=cached.read()
                        else:
                            raw_chip=np.stack([datasets[b].read(1,window=window,masked=False) for b in BANDS])
                            with rasterio.open(target,'w',driver='GTiff',width=SIDE,height=SIDE,count=7,dtype='uint16',crs=ds.crs,transform=affine,compress='deflate') as dst:
                                dst.write(raw_chip)
                                for n,b in enumerate(BANDS,1):dst.set_band_description(n,b)
                                dst.update_tags(scene_id=item['id'],observation_date=date,point_id=point['id'],note='Raw DN and bitfields; QA zero is valid. Reflectance DN*0.0000275-0.2; see manifest. No global nodata value.')
                        scales=[item['assets'][b]['raster:bands'][0] for b in BANDS[:4]]
                        reflectance=np.stack([raw_chip[i].astype('float32')*s['scale']+s['offset'] for i,s in enumerate(scales)])
                        valid=quality_mask(*raw_chip[4:])&np.all(raw_chip[:4]>0,axis=0)&np.all(np.isfinite(reflectance)&(reflectance>=0)&(reflectance<=1),axis=0)
                        cx,cy=(~affine)*(x[0],y[0]);central=valid[14:17,14:17]
                        png=output/'thumbnails'/f'{base}.png';thumbnail(reflectance,valid,(cx,cy),png)
                        rec.update({'chip':target.relative_to(output).as_posix(),'chipSha256':digest(target),'thumbnail':png.relative_to(output).as_posix(),'thumbnailSha256':digest(png),
                            'chipClearPercent':round(float(valid.mean()*100),4),'centralNineClearPixels':int(central.sum()),'centralNineClear':bool(central.all()),
                            'pointPixelXY':[cx,cy],'grid':{'crs':'EPSG:32642','transform':list(affine)[:6],'width':SIDE,'height':SIDE},
                            'centralWaterQaPixels':int(((raw_chip[4,14:17,14:17]&128)>0).sum()),
                            'aerosolRetrievalInvalidPixels':int(((raw_chip[6]&2)==0).sum()),'interpolatedAerosolPixels':int(((raw_chip[6]&32)!=0).sum())})
                    except Exception as error:rec.update(status='unavailable',reason=type(error).__name__+' while reading or validating a bounded chip')
                    records.append((point,rec))
        except Exception as error:
            records=[(p,{'year':int(item['properties']['datetime'][:4]),'month':int(item['properties']['datetime'][5:7]),'sceneId':item['id'],'status':'unavailable','reason':type(error).__name__+' opening or validating source COGs'}) for p in group['points']]
        finally:
            for ds in datasets.values():ds.close()
        with lock:
            for point,rec in records:point['observations'].append(rec)
            completed[0]+=len(records);print('Completed windows',completed[0],'/',len(selection),item['id'],sum(r['status']=='available' for _,r in records),'available',flush=True)
        return records
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in as_completed([pool.submit(scene_job,g) for g in groups.values()]):future.result()
    for point in points:
        point['observations'].sort(key=lambda r:(r['year'],r['month']));point['qualityReady']=quality_ready(point['observations'])
    scenes=[]
    for group in groups.values():
        f=group['item'];scenes.append({'id':f['id'],'datetime':f['properties']['datetime'],'platform':f['properties']['platform'],'collection':'landsat-c2-l2','category':'T1','assets':{b:{'href':f['assets'][b]['href'],'rasterBands':f['assets'][b].get('raster:bands')} for b in BANDS}})
    result={'schemaVersion':1,'checkedAt':now(),'districtGeneration':manifest['generated_at'],'pointSampleSha256':locked['pointSampleSha256'],'sourceManifestSha256':digest(work/'source-manifest.json'),'selectionSha256':digest(lockpath),'selectionRule':locked['rule'],
        'catalogSha256':{str(y):digest(work/f'catalog-{y}.json') for y in (2018,2025)},'counts':{'points':80,'expectedObservations':320,'availableObservations':sum(r['status']=='available' for p in points for r in p['observations']),'qualityReady':sum(p['qualityReady'] for p in points)},
        'qaRule':'Reject QA_PIXEL bits 0–5; confidence bit pairs at 8,10,12,14 must be <2; QA_RADSAT must equal zero (includes saturation/terrain occlusion); reject high aerosol bits6–7=3; raw optical DN>0 and all four reflectances within [0,1]. Water is retained. Invalid/interpolated aerosol retrievals are counted, not automatically excluded. QA zero is valid.',
        'qualityReadyRule':'All 4 selected July/August observations available; each central 3x3 fully valid and each 31x31 chip at least 80% valid. Purely an imagery-quality queue, not a reference label or confidence claim.',
        'radiometry':'Per-asset metadata scale 0.0000275 and offset -0.2; fixed display range 0 to 0.35; gamma 1/1.8. Four reflectance + three QA raw DN bands in native 30m GeoTIFF, no nodata metadata because QA zero is valid.',
        'limitations':['Independent Landsat sensor evidence; not independent high-resolution or field labels.','30 m imagery cannot reliably resolve smallest 10 m changes or approximately 0.1 ha patches.','QA is imperfect; mountain shadows, haze, mixed pixels and terrain effects require human uncertainty flags.','Only one preselected acquisition per month; failures and insufficient quality are retained without replacement.','A quality-selected subset is not an unbiased district accuracy sample.','No model prediction, candidate geometry, or prediction key was accessed. No reference labels were assigned.'],
        'sources':[QA_SOURCE,SCALE_SOURCE,'https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2'],'scenes':scenes,'points':points,'accuracyPercent':None}
    (output/'manifest.json').write_text(json.dumps(result,indent=2))
    with (output/'review-labels.csv').open('w',newline='') as file:
        writer=csv.writer(file);writer.writerow(['id','longitude','latitude','baseline_2018_tree','endpoint_2025_tree','reference_loss','confidence','image_dates','image_source','reviewer','notes'])
        for p in points:writer.writerow([p['id'],p['longitude'],p['latitude'],'','','','',';'.join(r['date'] for r in p['observations'] if r['status']=='available'),'Landsat-8 C2 L2','',''])
    write_report(output,result);print(json.dumps(result['counts']),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--work',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--workers',type=int,default=3);args=parser.parse_args()
    build(args.work,args.output,max(1,min(4,args.workers)))
