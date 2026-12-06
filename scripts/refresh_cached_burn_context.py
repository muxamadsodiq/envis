"""Re-decode frozen MODIS cache for a new district version, without network or deployment."""
import argparse
from collections import Counter
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
from shapely.geometry import shape
from scripts.burn_corroboration import read_item,overlap_candidates


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def geometry_key(geometry):return hashlib.sha256(shape(geometry).normalize().wkb).hexdigest()


def refresh(args):
 old=json.loads(args.prior_summary.read_text());old_manifest=json.loads(args.prior_manifest.read_text());manifest_raw=args.manifest.read_bytes();candidate_raw=args.candidates.read_bytes();manifest=json.loads(manifest_raw);candidates=json.loads(candidate_raw)
 if args.manifest.read_bytes()!=manifest_raw:raise ValueError('Manifest changed during read')
 if old['districtGeneration']==manifest['generated_at']:raise ValueError('Expected a newly published generation')
 aoi=shape(manifest['aoi'])
 if not aoi.equals(shape(old_manifest['aoi'])):raise ValueError('District AOI differs; frozen subset cache cannot be assumed to cover it')
 cache_key=hashlib.sha256(json.dumps(old_manifest['aoi'],sort_keys=True).encode()).hexdigest()[:16];cache=args.cache/cache_key
 products=[];cells=[]
 for prior in old['products']:
  if prior['state']!='read':raise ValueError('Prior product was not successfully read')
  if not (cache/f'{prior["id"]}.npz').is_file():raise ValueError('Missing frozen cache file; network fallback is forbidden')
  item={'id':prior['id'],'properties':{'start_datetime':prior['month']+'-01T00:00:00Z'}}
  product,features=read_item(item,{},aoi,cache)
  if product['state']!='read' or product['arraySha256']!=prior['arraySha256']:raise ValueError('Cached MODIS product failed integrity verification')
  products.append(product);cells.extend(features)
 unique={}
 for cell in cells:unique.setdefault((geometry_key(cell['geometry']),cell['properties']['date']),cell)
 cells=list(unique.values());overlaps=overlap_candidates(candidates,cells)
 prior_by_shape={}
 if sha(args.prior_candidates)!=old['candidateSha256']:raise ValueError('Prior candidate snapshot hash differs')
 for feature in json.loads(args.prior_candidates.read_text())['features']:
  identity=feature['properties']['id'];evidence=old['candidates'][identity];key=geometry_key(feature['geometry'])
  if evidence.get('geometrySha256') and evidence['geometrySha256']!=key:raise ValueError('Prior geometry hash differs')
  prior_by_shape[(key,evidence['year'],tuple(sorted(evidence['burnIds'])),tuple(evidence['dates']))]=(identity,evidence)
 matched_prior=0
 for feature in candidates['features']:
  identity=feature['properties']['id'];record=overlaps[identity];key=geometry_key(feature['geometry']);record['geometrySha256']=key
  if record['burnIds']:
   match=prior_by_shape.get((key,record['year'],tuple(sorted(record['burnIds'])),tuple(record['dates'])))
   if match:
    prior_id,prior_record=match;matched_prior+=1
    record['priorSpatialMatch']={'generation':old['districtGeneration'],'candidateId':prior_id,'match':'Exact normalized geometry, assigned year, MODIS cell IDs and dates','priorHadSpectralEvidence':prior_record.get('dnbr') is not None}
   record['reason']='Positive-area same-year MODIS overlap; current-version compatible temporal/spectral evidence has not been computed. Prior endpoint evidence is not inherited.'
  # The supplemented endpoint data were not re-read: no previous cause or dNBR is promoted.
  assert record['dnbr'] is None and record['presumedCause']=='unknown'
 retained=('schemaVersion','source','sourceUrl','qualityGuide','requestedYears','catalogAbsentMonths','readMonths','failedProducts')
 result={k:old[k] for k in retained}
 result.update(createdAt=datetime.now(timezone.utc).isoformat(),observationRetrievalAt=old.get('observationRetrievalAt',old['createdAt']),districtGeneration=manifest['generated_at'],
  candidateSha256=hashlib.sha256(candidate_raw).hexdigest(),manifestSha256=hashlib.sha256(manifest_raw).hexdigest(),products=products,acceptedDistrictCellDates=len(cells),candidates=overlaps,counts=dict(Counter(v['state'] for v in overlaps.values())),
  spectralEvidenceReusedCandidates=0,spectralEvidenceMissingOverlapCandidates=sum(bool(v['burnIds']) for v in overlaps.values()),priorExactSpatialMatches=matched_prior,
  refreshMethod='Re-decoded all frozen cached MODIS arrays and checked array hashes; recomputed exact new candidate intersections. No network data retrieval and no prior spectral/cause inheritance.',
  reusedObservationSummarySha256=sha(args.prior_summary),geometryHashMethod='SHA-256 of Shapely-normalized WKB in EPSG:4326',burnCellsUrl='burn-cells.geojson',
  limitations=[
   'MODIS cell overlap is contextual evidence, not fire causation, burned hectares or proof that a small mapped candidate burned.',
   'The nominal 500 m product has roughly 463 m native cells; counts are cells/dates rather than independent fire events.',
   'Acceptance requires valid calendar burn day, land and sufficient-data flags, full mapping period and no special-condition code; contextual relabeling is retained and exposed.',
   'The 78-product catalog and six absent months are frozen at observationRetrievalAt; this refresh does not claim to have checked current catalog availability.',
   'Missing products, QA filtering, unobserved pixels and small burns prevent interpreting absence as no fire. Coverage counts are native pixel centres, not hectares.',
   'Supplemental endpoint inputs can differ. No old dNBR value or cause was inherited, even for an exact spatial/year match. Current compatible temporal/spectral evidence remains missing.',
   'Candidate IDs are generation-specific. Every association binds both exact candidate-file and district-manifest SHA-256.'])
 args.output.mkdir(parents=True,exist_ok=True)
 if (args.output/'summary.json').exists():raise ValueError('Refusing to overwrite an existing named audit')
 (args.output/'source-manifest.json').write_bytes(manifest_raw);(args.output/'source-candidates.geojson').write_bytes(candidate_raw)
 (args.output/'burn-cells.geojson').write_text(json.dumps({'type':'FeatureCollection','features':cells},separators=(',',':'))+'\n');result['observationCellsSha256']=sha(args.output/'burn-cells.geojson')
 (args.output/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
 print(json.dumps({k:result[k] for k in ('districtGeneration','candidateSha256','acceptedDistrictCellDates','counts','priorExactSpatialMatches','spectralEvidenceReusedCandidates','spectralEvidenceMissingOverlapCandidates')},indent=2))

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--prior-summary',type=Path,required=True);p.add_argument('--prior-manifest',type=Path,required=True);p.add_argument('--prior-candidates',type=Path,required=True);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--candidates',type=Path,required=True);p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True);refresh(p.parse_args())
