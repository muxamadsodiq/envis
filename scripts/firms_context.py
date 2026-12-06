"""Optional, version-bound FIRMS point context. No causal or reference labels."""
import argparse
from collections import Counter
import csv
from datetime import date,datetime,timezone
import hashlib
import html
import json
import math
from pathlib import Path
import re
import time
import requests
from rasterio.warp import transform_geom,transform_bounds
from shapely.geometry import Point,shape,mapping
from shapely.strtree import STRtree

BASE='https://firms.modaps.eosdis.nasa.gov/data/country/'
INDEX=BASE+'yearly_summary_files.txt'
YEARS=tuple(range(2018,2026))
SENSORS=('modis','viirs-snpp','viirs-jpss1')
GUIDE='https://firms.modaps.eosdis.nasa.gov/data/country/AttributesReadme.txt'
NOTES='https://firms.modaps.eosdis.nasa.gov/alerts/notes.php'


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def temporal_relation(day,year):
 d=date.fromisoformat(day)
 if date(year-1,9,1)<=d<date(year,7,1):return 'between_summer_windows'
 if date(year,7,1)<=d<=date(year,8,31):return 'during_candidate_summer'
 if date(year,9,1)<=d<=date(year,12,31):return 'after_candidate_summer_same_year'
 return 'outside_comparison_interval'


def parse_detection(row,sensor,year,line):
 day=date.fromisoformat(row['acq_date']);clock=row['acq_time'].zfill(4)
 if day.year!=year or not re.fullmatch(r'\d{4}',clock):raise ValueError('Invalid acquisition year/time')
 observed=datetime(day.year,day.month,day.day,int(clock[:2]),int(clock[2:]),tzinfo=timezone.utc)
 lon,lat,scan,track,frp=[float(row[k]) for k in ('longitude','latitude','scan','track','frp')]
 if not all(math.isfinite(x) for x in (lon,lat,scan,track,frp)) or not (-180<=lon<=180 and -90<=lat<=90 and 0<scan<=20 and 0<track<=20):raise ValueError('Invalid location or dimensions')
 expected='MODIS' if sensor=='modis' else 'VIIRS'
 if row['instrument']!=expected:raise ValueError('Unexpected instrument')
 confidence=row['confidence'].strip().lower();version=row['version'].strip();kind=row.get('type','').strip();reasons=[]
 if re.search(r'(?:nrt|urt|rt)$',version,re.I):reasons.append('not_standard_processing')
 if not version:reasons.append('missing_version')
 if kind!='0':reasons.append('type_not_presumed_vegetation')
 if sensor=='modis':
  conf=float(confidence)
  if not 0<=conf<=100:raise ValueError('Invalid MODIS confidence')
  if conf<80:reasons.append('below_predeclared_MODIS_80_screen')
 else:
  if confidence not in ('l','n','h'):raise ValueError('Unknown VIIRS confidence')
  if confidence=='l':reasons.append('low_VIIRS_confidence')
 if frp<0:reasons.append('negative_radiative_power')
 return {'id':f'{sensor}-{year}-row{line}','sourceFile':f'{sensor}_{year}_Uzbekistan.csv','sourceRow':line,
  'longitude':lon,'latitude':lat,'observedAt':observed.isoformat().replace('+00:00','Z'),'date':day.isoformat(),
  'sensor':sensor,'satellite':row['satellite'],'instrument':expected,'confidence':confidence,'version':version,
  'inferredHotspotType':kind or None,'scanKm':scan,'trackKm':track,'frpMw':frp,'daynight':row['daynight'],
  'screenRadiusM':math.hypot(scan,track)*500,'accepted':not reasons,'excludedReasons':reasons,'presumedCause':'unknown'}


def acquire(cache):
 cache.mkdir(parents=True,exist_ok=True);indexpath=cache/'yearly_summary_files.txt'
 if not indexpath.exists():
  r=requests.get(INDEX,timeout=30);r.raise_for_status();indexpath.write_bytes(r.content)
 index={r['filename']:r for r in csv.DictReader(indexpath.read_text().splitlines())};records=[]
 for sensor in SENSORS:
  for year in YEARS:
   name=f'{sensor}_{year}_Uzbekistan.csv';url=f'{BASE}{sensor}/{year}/{name}';entry=index.get(name)
   rec={'filename':name,'sensor':sensor,'year':year,'url':url,'state':'unavailable'}
   if entry is None:rec['reason']='Absent from frozen official country index';records.append(rec);continue
   rec.update(expectedBytes=int(entry['size']),officialUpdated=entry['updated'])
   try:
    target=cache/name
    if not target.exists():
     time.sleep(1);r=requests.get(url,timeout=30);r.raise_for_status()
     if r.url!=url:raise ValueError('Unexpected source redirect')
     if len(r.content)!=int(entry['size']):raise ValueError('Official index size mismatch')
     target.write_bytes(r.content)
    if target.stat().st_size!=int(entry['size']):raise ValueError('Cached official index size mismatch')
    rec.update(state='downloaded',bytes=target.stat().st_size,sha256=sha(target))
   except (requests.RequestException,OSError,ValueError) as error:rec['reason']=type(error).__name__
   records.append(rec)
 return records


def map_index(summary, report_path):
    """Keep only the nearest temporally admissible hotspot shown in the map."""
    visibility = {"between_summer_windows", "during_candidate_summer"}
    eligible = sorted((match for match in summary["matches"] if match["temporalRelation"] in visibility),
                      key=lambda match: (match["spatialRelation"] != "centroid_inside_candidate",
                                         match["distanceToCandidateM"], match["observedAt"], match["hotspotId"]))
    context = {}
    for match in eligible:
        context.setdefault(match["candidateId"], {
            "observedAt": match["observedAt"], "distanceM": match["distanceToCandidateM"],
            "inside": match["spatialRelation"] == "centroid_inside_candidate",
        })
    return {"districtGeneration": summary["districtGeneration"], "candidateSha256": summary["candidateSha256"],
            "counts": summary["counts"], "report": report_path, "candidates": context}


def run(args):
 rawmanifest=args.manifest.read_bytes();manifest=json.loads(rawmanifest);rawcandidates=args.candidates.read_bytes()
 if args.manifest.read_bytes()!=rawmanifest:raise ValueError('District generation changed while reading')
 candidates=json.loads(rawcandidates);key=hashlib.sha256(rawcandidates).hexdigest()[:16]
 work=args.cache/key;work.mkdir(parents=True,exist_ok=True)
 for filename,data in [('district-manifest.json',rawmanifest),('district-candidates.geojson',rawcandidates)]:
  path=work/filename
  if path.exists() and path.read_bytes()!=data:raise ValueError('Frozen district snapshot differs')
  path.write_bytes(data)
 sources=acquire(args.cache);aoi=shape(transform_geom('EPSG:4326','EPSG:32642',manifest['aoi']))
 geometries=[shape(transform_geom('EPSG:4326','EPSG:32642',f['geometry'])) for f in candidates['features']];tree=STRtree(geometries)
 # scan/track parser permits at most 20 km each. This generous prefilter cannot omit a retained footprint-screen candidate.
 bounds=transform_bounds('EPSG:32642','EPSG:4326',*aoi.buffer(math.hypot(20,20)*500).bounds)
 detections=[];matches=[];duplicates=0;seen=set()
 for source in sources:
  if source['state']!='downloaded':continue
  source.update(rows=0,invalidRows=0,duplicateRows=0,acceptedCountryRows=0,districtContextRows=0,acceptedDistrictCentreRows=0)
  dates=[];versions=Counter();types=Counter();satellites=Counter()
  with (args.cache/source['filename']).open(newline='') as file:
   for line,row in enumerate(csv.DictReader(file),2):
    source['rows']+=1
    try:d=parse_detection(row,source['sensor'],source['year'],line)
    except (ValueError,KeyError,TypeError):source['invalidRows']+=1;continue
    versions[d['version']]+=1;types[str(d['inferredHotspotType'])]+=1;satellites[d['satellite']]+=1;dates.append(d['observedAt'])
    identity=hashlib.sha256((d['sensor']+'\n'+json.dumps(row,sort_keys=True)).encode()).digest()
    if identity in seen:source['duplicateRows']+=1;duplicates+=1;continue
    seen.add(identity);source['acceptedCountryRows']+=int(d['accepted'])
    if not(bounds[0]<=d['longitude']<=bounds[2] and bounds[1]<=d['latitude']<=bounds[3]):continue
    point=shape(transform_geom('EPSG:4326','EPSG:32642',mapping(Point(d['longitude'],d['latitude']))))
    distance=aoi.distance(point)
    if distance>d['screenRadiusM']:continue
    d['centreInsideDistrict']=aoi.covers(point);d['distanceToDistrictM']=round(distance,3);source['districtContextRows']+=1
    source['acceptedDistrictCentreRows']+=int(d['accepted'] and d['centreInsideDistrict']);detections.append(d)
    if not d['accepted']:continue
    for idx in tree.query(point,predicate='dwithin',distance=d['screenRadiusM']):
     f=candidates['features'][int(idx)];props=f['properties'];year=int(props['year']);dist=point.distance(geometries[int(idx)]);relation=temporal_relation(d['date'],year)
     matches.append({'candidateId':props['id'],'candidateYear':year,'candidateGeometrySha256':hashlib.sha256(json.dumps(f['geometry'],sort_keys=True,separators=(',',':')).encode()).hexdigest(),
       'hotspotId':d['id'],'observedAt':d['observedAt'],'sensor':d['sensor'],'distanceToCandidateM':round(dist,3),'screenRadiusM':round(d['screenRadiusM'],3),
       'spatialRelation':'centroid_inside_candidate' if geometries[int(idx)].covers(point) else 'pixel_extent_proximity_only',
       'sameCalendarYear':int(d['date'][:4])==year,'temporalRelation':relation,'cause':'unknown',
       'state':'hotspot_context_only','spectralTemporalEvidence':None})
  source.update(firstCountryDetectionUtc=min(dates) if dates else None,lastCountryDetectionUtc=max(dates) if dates else None,versions=dict(versions),inferredTypes=dict(types),satellites=dict(satellites))
  print(source['filename'],source['rows'],'rows;',source['districtContextRows'],'district context',flush=True)
 output=args.output/key;output.mkdir(parents=True,exist_ok=True)
 eligible=[m for m in matches if m['temporalRelation'] in ('between_summer_windows','during_candidate_summer')]
 counts={'candidatePatches':len(candidates['features']),'sourceFilesDownloaded':sum(s['state']=='downloaded' for s in sources),'sourceFilesRequested':24,
 'countryRows':sum(s.get('rows',0) for s in sources),'invalidCountryRows':sum(s.get('invalidRows',0) for s in sources),'exactDuplicateRows':duplicates,
 'districtContextDetectionsAllQualities':len(detections),'acceptedContextDetections':sum(d['accepted'] for d in detections),
 'acceptedCentresInsideDistrict':sum(d['accepted'] and d['centreInsideDistrict'] for d in detections),
 'candidateHotspotSpatialPairsAllYears':len(matches),'candidateHotspotPairsInComparisonWindows':len(eligible),
 'candidatesWithComparisonWindowHotspotContext':len({m['candidateId'] for m in eligible}),'candidatesWithSameCalendarYearHotspotProximity':len({m['candidateId'] for m in matches if m['sameCalendarYear']}),
 'comparisonWindowDistinctHotspots':len({m['hotspotId'] for m in eligible}),
 'comparisonWindowCentroidInsideCandidates':len({m['candidateId'] for m in eligible if m['spatialRelation']=='centroid_inside_candidate'}),
 'comparisonWindowCentroidInsidePairs':sum(m['spatialRelation']=='centroid_inside_candidate' for m in eligible),
 'causesAssigned':0}
 limits=['Hotspots indicate thermal anomalies within coarse satellite pixels; their centroids are not precise fire locations or burn perimeters.',
 'Proximity uses half the scan/track diagonal in EPSG:32642 as a circular search screen. Actual pixel orientation and geolocation error are not available; this is not a measured footprint overlap.',
 'The intersummer window is Sep 1 of the preceding year through Jun 30 of the candidate year; July–August detections overlap the composite window and have unresolved before/after timing.',
 'Same-year September–December detections occur after the candidate summer and cannot corroborate a preceding summer change.',
 'The model candidate year is not an independently observed fire date. No dated local spectral change pair was evaluated by this audit; every cause stays unknown.',
 'Standard processing, type 0, MODIS confidence ≥80 / VIIRS nominal or high are predeclared screening rules, not ground truth. Presumed vegetation type can be wrong and does not mean forest.',
 'These are detection-only country CSVs, not observation/clear-sky coverage. No detection is not evidence of no fire; clouds, smoke, canopy, small/cool fires and overpass timing can hide fires.',
 'Only Uzbekistan country files were retrieved. Nearby foreign-centre pixels that extend into the district can be absent. NOAA-20 starts during 2018; NOAA-21 is not included in the listed yearly country service.',
 'Multiple sensors, pixels and dates can detect one event. Detections and candidate–hotspot pairs are not independent fires; no burned area hectares or affected candidate area are inferred.']
 result={'schemaVersion':1,'checkedAt':datetime.now(timezone.utc).isoformat(),'districtGeneration':manifest['generated_at'],'candidateSha256':hashlib.sha256(rawcandidates).hexdigest(),'districtManifestSha256':hashlib.sha256(rawmanifest).hexdigest(),
  'source':'NASA FIRMS official yearly country point CSVs, Uzbekistan, MODIS / VIIRS S-NPP / VIIRS NOAA-20','sourceIndex':{'url':INDEX,'sha256':sha(args.cache/'yearly_summary_files.txt')},
  'sourceGuide':GUIDE,'sourceCaveats':NOTES,'yearsRequested':list(YEARS),'sources':sources,'counts':counts,
  'districtObservationCoverage':None,'absenceInterpretation':'unknown; no-detection cannot establish no fire','defaultCandidateCause':'unknown','candidateYearMethod':manifest.get('loss_year_method'),
  'acceptanceRule':'Standard processing, inferred type 0, MODIS confidence >=80 or VIIRS n/h; finite nonnegative FRP and valid UTC/location/pixel dimensions.',
  'districtContextByYear':{str(y):{'allQualities':sum(int(d['date'][:4])==y for d in detections),'accepted':sum(int(d['date'][:4])==y and d['accepted'] for d in detections)} for y in YEARS},
  'pairTemporalRelations':dict(Counter(m['temporalRelation'] for m in matches)),'matches':matches,'limitations':limits,
  'citation':'Data courtesy of NASA/LANCE FIRMS. Official source URLs and locally computed SHA-256 hashes are supplied; the official index supplies byte sizes, not cryptographic hashes.',
  'disclaimerUrl':'https://www.earthdata.nasa.gov/data/tools/firms','hotspotsUrl':'hotspots.geojson','accuracyPercent':None}
 geo={'type':'FeatureCollection','districtGeneration':manifest['generated_at'],'candidateSha256':result['candidateSha256'],'features':[{'type':'Feature','geometry':mapping(Point(d['longitude'],d['latitude'])),'properties':d} for d in detections]}
 (output/'hotspots.geojson').write_text(json.dumps(geo,separators=(',',':')));result['hotspotsSha256']=sha(output/'hotspots.geojson');(output/'summary.json').write_text(json.dumps(result,indent=2))
 rows=[]
 for m in sorted(matches,key=lambda x:(x['candidateId'],x['observedAt'],x['sensor'])):
  rows.append('<tr>'+''.join(f'<td>{html.escape(str(m[k]))}</td>' for k in ('candidateId','candidateYear','observedAt','sensor','distanceToCandidateM','screenRadiusM','spatialRelation','temporalRelation'))+'</tr>')
 table='<div class="scroll"><table><thead><tr>'+''.join(f'<th>{x}</th>' for x in ('Candidate','Model year','Observed UTC','Sensor','Distance m','Screen radius m','Spatial relation','Temporal relation'))+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>'
 page='<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FIRMS fire context audit</title><style>body{font:16px/1.5 system-ui,sans-serif;max-width:1150px;margin:25px auto;padding:0 16px;color:#16312a}.scroll{overflow-x:auto}table{border-collapse:collapse;font-size:13px}td,th{border:1px solid #bccfc6;padding:7px;min-width:95px}code{overflow-wrap:anywhere}a{color:#145e54}.note{padding:16px;background:#fff0ce}</style><h1>FIRMS: dated hotspot context</h1>'
 page+=f'<p>Frozen district generation: <code>{manifest["generated_at"]}</code>. Checked {result["checkedAt"]}. Candidate SHA-256: <code>{result["candidateSha256"]}</code>.</p><p class="note"><strong>All causes remain unknown.</strong> This audit reports coincident or nearby thermal detections. It does not establish forest burning, fire causation, logging, burned area or model accuracy.</p><p>{counts["sourceFilesDownloaded"]}/24 official country files retrieved for 2018–2025. {counts["districtContextDetectionsAllQualities"]} detections intersect the district proximity screen across all qualities; {counts["acceptedContextDetections"]} pass the declared confidence/type screen. {counts["candidatesWithComparisonWindowHotspotContext"]} candidate patches have at least one screened hotspot nearby between the preceding summer and the end of their assigned summer. Only {counts["comparisonWindowCentroidInsideCandidates"]} of those candidates contain a hotspot centroid; the others are proximity-screen associations. These counts are context flags, not confirmed causes.</p>'
 page+='<p>Every acquisition below has its actual UTC date/time. Distances measure centroid-to-polygon distance; the circular radius uses half the reported scan/track diagonal and does not reconstruct a real pixel footprint. Rows outside the comparison interval remain visible to prevent same-place events in another year being conflated.</p><h2>Method and limitations</h2><ul>'+''.join('<li>'+html.escape(x)+'</li>' for x in limits)+'</ul>'
 page+='<p><a href="summary.json">Complete sources, checksums and associations</a> · <a href="hotspots.geojson">All district-context detections, including rejected rows</a> · <a href="'+INDEX+'">Official NASA country index</a> · <a href="'+GUIDE+'">NASA attributes and data-use guidance</a> · <a href="'+NOTES+'">NASA detection caveats</a></p><h2>All screened spatial associations</h2>'+table+'<p>Data courtesy of NASA/LANCE FIRMS. <a href="https://www.earthdata.nasa.gov/data/tools/firms">NASA data-use guidance and disclaimer</a>. No cause or human reference labels were assigned.</p></html>'
 (output/'report.html').write_text(page)
 if args.map_index:
  temporary = args.output/'latest.tmp'
  temporary.write_text(json.dumps(map_index(result, f'{key}/report.html'), separators=(',', ':'))+'\n')
  temporary.replace(args.output/'latest.json')
 print(json.dumps(counts),flush=True)

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--manifest',type=Path,required=True);p.add_argument('--candidates',type=Path,required=True);p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
 p.add_argument('--map-index',action='store_true',help='Write the generation-bound nearest hotspot map index alongside the archive')
 run(p.parse_args())
