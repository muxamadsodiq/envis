"""Prepare an allowlisted archival report; no upload or deployment actions."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil


def pick(data,keys):
    return {key:data[key] for key in keys if key in data}


def public_evidence(summary,reference,original,water):
    selection=summary['selection']
    if water['generated_from']!=selection['districtGeneration'] or water['loss_geojson_sha256']!=selection['candidateSha256']:
        raise ValueError('Water evidence generation/candidate binding differs from the locked temporal sample')
    result={'schemaVersion':1,'archivedCaseStudy':True,
        **pick(selection,('districtGeneration','candidateSha256','manifestSha256','lockedAt','rule')),
        **pick(summary,('checkedAt','completedAt','evidenceType','method','limitations')),
        'originalSelectionSha256':summary.get('selectionSha256'),
        'targets':[]}
    target_keys=('id','originalYear','originalCandidateAreaHa','bounds','candidatePixelCentres',
        'paired2025to2026Pixels','paired2025to2026CoveragePercent','threeSeasonPixels','threeSeasonCoveragePercent',
        'samePixelMedianNdvi','pairedMedianNdviChange2025to2026','rescreened2025DeclinePixels',
        'retainedDeclinePixels2026','retainedDeclinePercent','accuracyPercent','presumedCause','status')
    for target in summary['targets']:
        clean=pick(target,target_keys);clean['seasons']=[]
        for season in target.get('seasons',[]):
            record=pick(season,('year','queryStartDate','queryEndDate','sourceCollection','selectedDates','usedDates',
                'selectionPolicy','status','catalogueScenes','pixelsWithTwoDates','errorType'))
            record['scenes']=[pick(scene,('id','date','sceneCloudPercent','usableCandidatePixels','calibration')) for scene in season.get('scenes',[])]
            record['failures']=[pick(failure,('id','date','errorType','reason')) for failure in season.get('failures',[])]
            clean['seasons'].append(record)
        clean['artifacts']=[pick(artifact,('path','sha256')) for artifact in target.get('artifacts',[])]
        clean['referenceOverlap']={name:pick(record,('candidatePixels','validPixels','treePixels','treePercentOfValid','rasterSha256'))
            for name,record in reference.get('targets',{}).get(target['id'],{}).items()
            if name in ('forest-2018.tif','worldcover-2021.tif')}
        audit=original.get('targets',{}).get(target['id'],{})
        clean['originalCompositeAudit']=pick(audit,('ndviMedians','pairedNdviMedians','pairedPixels','originalThresholdPixels','medianOriginalDecline'))
        clean['originalCompositeAudit']['provenance']={}
        for year,blocks in audit.get('seasons',{}).items():
            clean['originalCompositeAudit']['provenance'][year]=[
                {'compositeSha256':block['sha256'],
                 'sources':[pick(scene,('id','date','collection','boa_calibration')) for scene in block.get('sources',[])]}
                for block in blocks]
        result['targets'].append(clean)
    return result


def prepare(source,water_path,destination):
    summary=json.loads((source/'summary.json').read_text())
    reference=json.loads((source/'reference-overlap.json').read_text())
    original=json.loads((source/'original-composite-audit.json').read_text())
    original['targets'].update(json.loads((source/'fallback-composite-audit.json').read_text())['targets'])
    water_raw=water_path.read_bytes();water=json.loads(water_raw)
    evidence=public_evidence(summary,reference,original,water)
    water_public=pick(water,('schema_version','generated_from','loss_geojson_sha256','water_raster_sha256','grid','method'))
    water_public['source_report_sha256']=hashlib.sha256(water_raw).hexdigest()
    water_public['reference']=pick(water['reference'],('dataset','attribution','official_url','class_url','mirror_url',
        'months','native_resolution_degrees','native_resolution_nominal_m','classification_codes','sources'))
    water_public['patches']={'BOS-00001':pick(water['patches']['BOS-00001'],('year','candidate_area_ha','candidate_pixels',
        'both_months_observed_pixels','unknown_pixels','both_months_water_pixels','both_months_water_ha',
        'both_months_water_fraction_of_candidate','both_months_water_fraction_of_observed','screened'))}
    evidence['waterCrosscheck']={'path':'water-crosscheck.json','sourceReportSha256':water_public['source_report_sha256'],
        'candidate':water_public['patches']['BOS-00001']}
    destination.mkdir(parents=True,exist_ok=True)
    for target in evidence['targets']:
        for artifact in target['artifacts']:
            name=artifact['path']
            if not re.fullmatch(r'BOS-\d{5}-(2018|2025|2026)\.tif',name):raise ValueError('Unexpected public artifact filename')
            if hashlib.sha256((source/name).read_bytes()).hexdigest()!=artifact['sha256']:raise ValueError('GeoTIFF checksum mismatch')
            shutil.copyfile(source/name,destination/name)
    (destination/'water-crosscheck.json').write_text(json.dumps(water_public,indent=2,allow_nan=False)+'\n')
    locked=json.loads((source/'selection.geojson').read_text())
    selection={'type':'FeatureCollection','districtGeneration':evidence['districtGeneration'],
        'candidateSha256':evidence['candidateSha256'],'features':[
            {'type':'Feature','geometry':feature['geometry'],'properties':pick(feature['properties'],('id','year','area','area_unit','district','temporal_evidence'))}
            for feature in locked['features']]}
    (destination/'selection.geojson').write_text(json.dumps(selection,separators=(',',':'))+'\n')
    evidence['selectionArtifact']={'path':'selection.geojson',
        'sha256':hashlib.sha256((destination/'selection.geojson').read_bytes()).hexdigest()}
    evidence['waterCrosscheck']['sha256']=hashlib.sha256((destination/'water-crosscheck.json').read_bytes()).hexdigest()
    (destination/'evidence.json').write_text(json.dumps(evidence,separators=(',',':'),allow_nan=False)+'\n')
    page=(source/'report.html').read_text()
    page=page.replace('<meta charset="utf-8">','<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">')
    page=page.replace('</style>', '.table-scroll{max-width:100%;overflow-x:auto;overscroll-behavior-inline:contain}.table-scroll table{min-width:1100px}.archive{background:#eaf2f1;padding:14px;border-left:4px solid #21685d}@media(max-width:600px){body{padding:0 14px;margin:20px auto}h1{font-size:25px}}\n</style>')
    page=page.replace('<table>','<div class="table-scroll" role="region" aria-label="Temporal comparison metrics, scroll horizontally" tabindex="0"><table>')
    page=page.replace('</table>','</table></div>')
    page=page.replace('<h1>Bo‘stonliq: limited 2026 temporal follow-up</h1>',
        '<h1>Archived case study: Bo‘stonliq temporal follow-up</h1>'
        '<p class="archive"><strong>Historical sample, not the latest district map.</strong> '
        'This report remains bound to district generation <code>'+evidence['districtGeneration']+'</code>. '
        'Its candidate IDs, areas and original model labels must not be transferred to later releases. '
        'The geographic sample was fixed before the 2026 analysis.</p>')
    patch=water_public['patches']['BOS-00001']
    water_note=('<section><h2>Independent baseline-water evidence: BOS-00001</h2><p>'
        '<a href="https://developers.google.com/earth-engine/datasets/catalog/JRC_GSW1_4_MonthlyHistory">'
        'JRC Global Surface Water Monthly History</a> labels water in both July and August 2018 over '
        f'<strong>{patch["both_months_water_ha"]:.2f} of {patch["candidate_area_ha"]:.2f} ha '
        f'({100*patch["both_months_water_fraction_of_candidate"]:.2f}%)</strong> of the locked polygon. '
        f'That is {patch["both_months_water_pixels"]:,} of {patch["candidate_pixels"]:,} model-grid cell centres; '
        f'{patch["unknown_pixels"]:,} were unobserved in either month. '
        'These are nominal 30 m reference classifications resampled nearest-neighbour onto the 10 m model grid, '
        'not independent 10 m water measurements. This strongly flags a baseline-water false positive in the original tree mask; '
        'it does not confirm forest loss or identify a cause. Mixed shoreline cells and reference errors remain possible.</p>'
        '<p><a href="water-crosscheck.json">Archived, generation-matched water evidence and source IDs</a>. '
        'Source: EC JRC/Google. The complete original water-report checksum is retained in this excerpt.</p></section>')
    page=page.replace('<h2>Interpretation and limits</h2>',water_note+'<h2>Interpretation and limits</h2>')
    start=page.index('<h2>Provenance and reproducibility</h2>')
    finish=page.index('<p>Data catalog:',start)
    page=page[:start]+('<h2>Provenance and reproducibility</h2><p><a href="evidence.json">Compact public evidence: '
        'scene IDs, dates, metrics and checksums</a> · <a href="selection.geojson">Archived locked footprints</a> · '
        '<a href="water-crosscheck.json">Independent baseline-water audit</a></p>')+page[finish:]
    (destination/'report.html').write_text(page)
    # Fail closed if a future source document starts carrying operational details.
    for path in destination.iterdir():
        if path.suffix not in ('.json','.geojson','.html'):continue
        text=path.read_text()
        if re.search(r'/home/|/Users/|ssh |ubuntu@|server\d*\.key|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?:token|secret)["\s]*:',text,re.I):
            raise ValueError(f'Operational/private detail found in public copy: {path.name}')
    print(json.dumps({'directory':str(destination),'files':sorted(p.name for p in destination.iterdir()),
                      'bytes':sum(p.stat().st_size for p in destination.iterdir())},indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=Path('run/temporal-corroboration/2026-12-06'))
    parser.add_argument('--water',type=Path,required=True,help='Full water audit from the same archived district generation')
    parser.add_argument('--output',type=Path,default=Path('run/temporal-public-copy'))
    args=parser.parse_args();prepare(args.source,args.water,args.output)
