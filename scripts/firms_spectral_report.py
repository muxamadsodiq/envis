"""Write a compact local/public copy only after scientific verification succeeds."""
import argparse
import hashlib
import html
import json
from pathlib import Path

import numpy as np
from PIL import Image,ImageDraw
import rasterio
from scipy.ndimage import binary_dilation


def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def number(x):return 'Unavailable' if x is None else f'{x:.4f}'

def build(work,output):
 s=json.loads((work/'summary.json').read_text());v=json.loads((work/'verification.json').read_text());direct=json.loads((work/'direct-source-check.json').read_text())
 assert v['summarySha256']==digest(work/'summary.json') and v['frozenTargetsVerified']==5 and v['calibratedSceneChipsVerified']==15 and len(direct)==4
 assert all(d['sameNative20mPixelVerified'] and abs(d['calibratedValue']-d['savedValue'])<1e-6 for d in direct)
 output.mkdir(parents=True,exist_ok=True);chosen=next(t for t in s['targets'] if t['id']=='BOS-00714');folder=work/chosen['id']
 with rasterio.open(folder/'terrain-and-masks.tif') as ds:inside=ds.read(4).astype(bool)
 rr,cc=np.nonzero(inside);r0=max(0,rr.min()-8);r1=min(inside.shape[0],rr.max()+9);c0=max(0,cc.min()-8);c1=min(inside.shape[1],cc.max()+9);border=(binary_dilation(inside)&~inside)[r0:r1,c0:c1];panels=[]
 for scene in sorted(chosen['scenes'],key=lambda r:r['datetime']):
  path=folder/scene['path'];assert digest(path)==scene['sha256']
  with rasterio.open(path) as ds:a=ds.read()
  rgb=np.moveaxis(np.nan_to_num(np.clip(a[[2,1,0],r0:r1,c0:c1]/.6,0,1))**(1/1.8),0,-1);pixels=(rgb*255).astype('uint8');pixels[~a[6,r0:r1,c0:c1].astype(bool)]=[100,100,100];pixels[border]=[255,255,255]
  image=Image.fromarray(pixels).resize(((c1-c0)*10,(r1-r0)*10),Image.Resampling.NEAREST);panel=Image.new('RGB',(max(440,image.width+20),image.height+65),'white');panel.paste(image,(10,50));draw=ImageDraw.Draw(panel);draw.text((10,8),scene['datetime'][:19]+' UTC',fill='black');draw.text((10,28),'B12 / B8A / red | 20 m | white: candidate edge',fill='black');panels.append(panel)
 w=max(x.width for x in panels);h=max(x.height for x in panels);montage=Image.new('RGB',(w*2,h*2),'#eeeeee')
 for i,img in enumerate(panels):montage.paste(img,((i%2)*w,(i//2)*h))
 montage.save(output/'BOS-00714-dated-panels.png',optimize=True)
 compact=dict(s)
 compact['verification']=dict(v,directSourcePixelChecks=direct)
 for t in compact['targets']:
  for scene in t['scenes']:
   scene.pop('path',None);scene.pop('controlMask',None)
  t['scientificArtifactChecksums']={x['file'].split('/')[-1]:x['sha256'] for x in t.pop('artifacts',[])}
 compact['figure']={'path':'BOS-00714-dated-panels.png','sha256':digest(output/'BOS-00714-dated-panels.png'),'bands':'B12 / B8A / red','stretch':[0,.6],'gamma':1/1.8,'resampling':'nearest display enlargement, no added resolution'}
 (output/'evidence.json').write_text(json.dumps(compact,indent=2))
 best=chosen['selectedPair'];outcomes=[];source_rows=[]
 reasons={'BOS-00032':'Selected post-event scenes are cloud/cirrus masked; no joint target support.','BOS-00639':'Both selected pre-event scenes are cloud/cirrus masked; no joint target support.','BOS-00714':'Four dated pairs meet the fixed target/control support rules; cause and forest status remain unconfirmed.','BOS-01899':'Selected winter pair lacks joint valid target support.','BOS-11022':'Only 3 native 20 m centres; fixed minimum is 10. Optical reads skipped.'}
 for t in compact['targets']:
  outcomes.append('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in (t['id'],t['hotspotUtc'],t['windowStart']+' to '+t['windowEnd'],t['candidateGridCentres'],reasons[t['id']]))+'</tr>')
  for sc in t['scenes']:
   source_rows.append('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in (t['id'],sc['id'],sc['datetime'],sc.get('candidateValidCentres'),sc.get('candidateSclCounts'),sc.get('sunElevation')) )+'</tr>')
 pairs=[]
 for p in chosen['pairs']:
  values=[p['preUtc'],p['postUtc'],f'{p["candidateValidCentres"]}/{p["candidateGridCentres"]}',p['matchedControlValidCentres'],number(p['targetMedianPreNbr']),number(p['targetMedianPostNbr']),number(p['targetMedianDnbr']),number(p['controlMedianPreNbr']),number(p['controlMedianPostNbr']),number(p['controlMedianDnbr']),number(p['medianControlAdjustedDnbr'])]
  pairs.append('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in values)+'</tr>')
 def table(headers,rows):return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+h+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>'
 page='<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Five FIRMS cases: dated spectral follow-up</title><style>body{font:16px/1.55 system-ui,sans-serif;max-width:1180px;margin:28px auto;padding:0 18px;color:#17312a}.scroll{overflow-x:auto}table{border-collapse:collapse;font-size:13px;width:100%}td,th{border:1px solid #c5d1cb;padding:9px;vertical-align:top;min-width:85px}th{background:#eef5f0}code{overflow-wrap:anywhere}a{color:#155e57}img{max-width:100%;height:auto}.note{background:#fff0ce;padding:18px;border-left:4px solid #a67823}h2{margin-top:30px}</style><h1>Five FIRMS cases: dated spectral follow-up</h1>'
 page+=f'<p>Archived district generation: <code>{s["districtGeneration"]}</code>. Checked {s["checkedAt"]}. Candidate SHA-256: <code>{s["candidateSha256"]}</code>.</p><p class="note"><strong>One measured NBR decrease; forest status and cause remain unconfirmed.</strong> BOS-00714 has a cloud-screened spectral decrease around the June 30, 2025 hotspot. Its immediate pre-event median NDVI is {best["targetMedianPreNdvi"]:.3f}, and 29 of 30 centres are SCL class 5 (not vegetated). That challenges a forest interpretation. SCL and NDVI alone do not establish land cover or cause. No target is labelled as forest fire, logging or confirmed forest loss.</p>'
 page+=f'<p>The nearest supported pair is <strong>{best["preUtc"]}</strong> to <strong>{best["postUtc"]}</strong>, approximately 48 hours. The actual hotspot time is <strong>{chosen["hotspotUtc"]}</strong>. All 30 native 20 m target centres pass the fixed joint QA rules, as do {best["matchedControlValidCentres"]:,} preselected matched control centres. Median target pixel dNBR is {best["targetMedianDnbr"]:.4f}; control median pixel dNBR is {best["controlMedianDnbr"]:.4f}; their difference is {best["medianControlAdjustedDnbr"]:.4f}.</p>'
 page+='<p>dNBR = NBR before − NBR after, where NBR = (B8A − B12)/(B8A + B12). Positive dNBR is a decrease in NBR. Each median change uses the same valid pixels at both dates. A median of pixel changes generally differs from the difference of the two separate medians. These are descriptive values, not independent accuracy samples or confidence intervals.</p><h2>All five frozen outcomes</h2>'+table(['Candidate','Hotspot UTC','Frozen event-season window','Native candidate centres','Outcome'],outcomes)
 page+='<h2>BOS-00714: actual target and control readings</h2>'+table(['Pre-image UTC','Post-image UTC','Valid target centres','Valid control centres','Target NBR before','Target NBR after','Target median pixel dNBR','Control NBR before','Control NBR after','Control median pixel dNBR','Control-adjusted dNBR'],pairs)
 page+=f'<p>Nearest-pair target NDVI: {best["targetMedianPreNdvi"]:.4f} → {best["targetMedianPostNdvi"]:.4f}; control NDVI: {best["controlMedianPreNdvi"]:.4f} → {best["controlMedianPostNdvi"]:.4f}. Target/control median elevation: {best["targetMedianElevationM"]:.1f}/{best["controlMedianElevationM"]:.1f} m; slope: {best["targetMedianSlopeDeg"]:.1f}/{best["controlMedianSlopeDeg"]:.1f}°. Four frozen combinations give positive adjusted dNBR from 0.2213 to 0.2858, including a Sentinel-2B to Sentinel-2B pair. They share dates/pixels and are not four independent validations.</p>'
 page+='<h2>Dated false-colour panels</h2><p>White marks the candidate edge. B12/B8A/red uses the same 0–0.6 reflectance stretch and gamma 1/1.8 throughout. Each native 20 m pixel is enlarged by nearest neighbour. Gray denotes invalid QA. This is a spectral display, not a land-cover classification or true-colour image.</p><a href="BOS-00714-dated-panels.png"><img src="BOS-00714-dated-panels.png" alt="Four exact-dated false-colour panels for the same candidate area"></a>'
 page+='<h2>Frozen method and remaining uncertainty</h2><p>The five exact centroid-inside cases were fixed before raster reads. Windows are ±21 calendar days, clipped to the hotspot’s meteorological season and calendar year; these are event-season checks, not the original July–August endpoint comparison. Scenes share the MGRS tile and relative orbit. Two nearest distinct pre/post dates were locked where available. All outcomes and failed support are retained.</p><p>B8A and B12 use their aligned native 20 m grid. Per-asset calibration is applied explicitly (scale 0.0001, offset −0.1 for these sources). Red is bilinearly resampled from 10 m. QA admits SCL 4/5 with one-cell erosion, finite [0,1] reflectances and nontrivial ratio denominators. Each accepted pair needs at least 10 valid candidate centres, 70% target coverage and 50 valid controls.</p><p>Controls are selected from pre-event values only, in a 500–1,500 m ring. They exclude mapped candidates plus 40 m and known contemporaneous FIRMS proximity screens plus 100 m. Matching uses elevation ±50 m, slope ±5°, aspect ±45° when target slope is at least 5°, pre-NBR ±0.10 and pre-NDVI ±0.15. Terrain is native 30 m Copernicus DEM-derived data resampled nearest. Controls can still contain unknown disturbance or different land management. Clouds, haze, moisture, crop/soil changes, geometry and residual calibration effects remain possible explanations. The baseline tree designation requires independent review.</p>'
 page+='<h2>Exact spectral source IDs and target QA</h2>'+table(['Candidate','Sentinel-2 scene ID','Acquisition UTC','Valid target centres','SCL class counts','Sun elevation °'],source_rows)
 page+='<p><a href="evidence.json">Compact evidence, public source URLs, calibration, hashes and verification</a> · <a href="https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a">Sentinel-2 Collection 1 source catalog</a> · <a href="https://sentiwiki.copernicus.eu/web/s2-processing">Copernicus processing and SCL documentation</a> · <a href="https://sentiwiki.copernicus.eu/web/s2-products">Copernicus reflectance conventions</a> · <a href="https://registry.opendata.aws/copernicus-dem/">Copernicus DEM source</a></p><p>All 15 scene chips, eight pre-only control masks and 14 dated pair metrics were verified against saved scientific arrays. Four independent raw-COG pixel checks confirmed the supported pre/post B8A/B12 calibration. No causal labels or accuracy estimates were assigned.</p></html>'
 (output/'report.html').write_text(page);print(output,flush=True)

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();build(a.work,a.output)
