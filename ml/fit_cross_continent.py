"""Train geographic holdouts on a Mac; compare identical external references."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
import platform
from time import perf_counter

import joblib
import numpy as np

from ml.cause_features import CLASSES, FEATURES
from ml.train_causes import metrics, new_model


def source_key(site):
    return site['authority'],site['source_event'],site['label']


def sample_array(rows):
    return np.array([[row['features'][name] for name in FEATURES] for row in rows])


def great_circle(a, b):
    lon_a, lat_a = np.deg2rad([a['longitude'], a['latitude']])
    lon_b, lat_b = np.deg2rad([b['longitude'], b['latitude']])
    hav = np.sin((lat_b-lat_a)/2)**2 + np.cos(lat_a)*np.cos(lat_b)*np.sin((lon_b-lon_a)/2)**2
    return float(2*6371.0*np.arcsin(np.sqrt(np.clip(hav,0,1))))


def fit(europe, other, external_weight=1):
    values = sample_array(europe + other)
    labels = [row['label'] for row in europe+other]
    keys = [('EU',row['cluster'] or row['id'],row['event_year'],
             row['label'],round(row['longitude']/2),round(row['latitude']/2)) for row in europe]
    keys += [source_key(row['site']) for row in other]
    counts = Counter(keys)
    weights = [(external_weight if i>=len(europe) else 1)/counts[key] for i,key in enumerate(keys)]
    return new_model().fit(values,labels,sample_weight=weights)


def summary(rows, source):
    expected=[r['reference'] for r in rows]
    predicted=[r[source] for r in rows]
    by_class=metrics(expected,predicted)
    active=[d['f1'] for d in by_class.values() if d['f1'] is not None]
    return dict(macro_f1=float(np.mean(active)) if active else None,
                accuracy=float(np.mean(np.array(expected)==np.array(predicted))) if rows else None,
                class_metrics=by_class)


def geography(row):
    return row['site']['continent'],row['site']['region']


def spatial_split(rows, group, group_by=geography):
    tested = [row for row in rows if group_by(row)==group]
    test_keys = {source_key(row['site']) for row in tested}
    nearby = {source_key(row['site']) for row in rows if group_by(row)!=group
              and any(great_circle(row['site'], test['site'])<100 for test in tested)}
    trained = [row for row in rows if source_key(row['site']) not in test_keys | nearby]
    return trained,tested


def predict_events(model, rows):
    by_event = defaultdict(list)
    for row, probabilities in zip(rows, model.predict_proba(sample_array(rows)), strict=True):
        by_event[source_key(row['site'])].append(probabilities)
    return {key: str(model.classes_[np.argmax(np.mean(probabilities, axis=0))])
            for key, probabilities in by_event.items()}


def event_counts(rows):
    return Counter(key[-1] for key in {source_key(row['site']) for row in rows})


def choose_weight(europe, outside):
    groups=sorted({geography(row) for row in outside})
    if len(groups)<2:
        return 1,{}
    scores={}
    for weight in (0.25,1,4,8):
        pairs=[]
        for group in groups:
            tr,te=spatial_split(outside,group)
            if not te:
                continue
            model=fit(europe,tr,weight)
            pairs.extend(dict(reference=key[-1],predicted=prediction)
                         for key,prediction in predict_events(model,te).items())
        scores[weight]=summary(pairs,'predicted')['macro_f1']
    return max(scores,key=scores.get),scores


def rows_in(source):
    files = [source] if source.is_file() else sorted(source.glob('*.json'))
    for file in files:
        loaded=json.loads(file.read_text())
        for record in loaded if isinstance(loaded,list) else [loaded]:
            yield record,file


def main():
    ap=ArgumentParser(description=__doc__)
    ap.add_argument('--europe-features',type=Path,required=True,help='Seasonal DISFOR features JSON')
    ap.add_argument('--references',type=Path,action='append',required=True,
                    help='Outside-Europe feature JSON file or directory. Repeat for additional sources.')
    ap.add_argument('--bostanliq-features',type=Path,help='Optional seasonal Bo‘stonliq reference cases')
    ap.add_argument('--output-dir',type=Path,default=Path('run/cross-continent-cause'))
    args=ap.parse_args()
    europe=json.loads(args.europe_features.read_text())['features']
    outside=[]
    used=set()
    for directory in args.references:
        for row,p in rows_in(directory):
            if row['status']!='ready':
                continue
            site=row['site']
            key=site['authority'],site['id']
            if key in used:
                continue
            if set(FEATURES)-row['features'].keys() or site.get('continent') in (None,'Europe'):
                raise ValueError(f'Invalid feature lineage in {p}')
            used.add(key)
            outside.append({**row,'label':site['label']})
    coverage=event_counts(outside)
    groups=sorted({geography(r) for r in outside})
    if not all(coverage[l]>=2 for l in CLASSES) or len(groups)<3:
        raise SystemExit(f'Not enough matched independent outside-Europe records: {coverage}, {groups}')
    start=perf_counter()
    baseline=fit(europe,[])
    results=[]
    fold_notes=[]
    for group in groups:
        tr,te=spatial_split(outside,group)
        assert {source_key(r['site']) for r in te}.isdisjoint(source_key(r['site']) for r in tr)
        weight,inner=choose_weight(europe,tr)
        model=fit(europe,tr,weight)
        base,aug=predict_events(baseline,te),predict_events(model,te)
        fold_notes.append(dict(held_out=group, european_train=len(europe), external_train=len(tr),
                               external_test_events=len(base), external_test_plots=len(te),
                               selected_external_weight=weight, inner_macro_f1=inner,
                               added_training_event_counts=dict(event_counts(tr))))
        event_rows=defaultdict(list)
        for row in te:
            event_rows[source_key(row['site'])].append(row)
        for key,rows in event_rows.items():
            s=rows[0]['site']
            results.append(dict(id=s['source_event'],authority=s['authority'],continent=group[0],region=group[1],
                actual_date=s.get('event_date'),event_year=s['event_year'],
                samples=[dict(id=r['site']['id'], dates=r['dates']) for r in rows],
                reference=key[-1],europe_only=base[key],combined=aug[key]))
    if len(results)!=sum(coverage.values()):
        raise ValueError('Every independent outside-Europe record must be tested once')
    final_weight,final_scores=choose_weight(europe,outside)
    final=fit(europe,outside,final_weight)
    district=[]
    if args.bostanliq_features:
        district=[r for r in json.loads(args.bostanliq_features.read_text())
                  if r.get('features') and r.get('reference_label') in CLASSES]
    district_results=[]
    if district:
        x=sample_array(district)
        for row,b,a in zip(district,baseline.predict(x),final.predict(x),strict=True):
            district_results.append(dict(id=row['id'], reference=row['reference_label'],
                                         europe_only=str(b), combined=str(a), dates=row['dates']))
    report=dict(
        experiment='seasonal Sentinel-2; same matched non-Europe observations held out from both comparisons',
        holdout='Leave one complete outside-Europe region out and purge training events within 100 km of every test point. External sample weighting is selected in spatial inner folds using training regions only. Multiple samples of one event share the event training weight, and their class probabilities are averaged for one evaluation prediction.',
        labels_limit='Inventory polygon representative points are proxy reference labels; no pixel-level field verification or global evaluation.',
        host=platform.platform(),european_plots=len(europe),external_plots=len(outside),
        sources={row['site']['authority']:row['site']['source_url'] for row in outside},
        external_events=sum(coverage.values()),external_reference_counts=dict(coverage),
        per_continent=dict(Counter(r['continent'] for r in results)),
        per_continent_plots=dict(Counter(r['site']['continent'] for r in outside)),
        final_external_weight=final_weight, final_inner_scores=final_scores,
        folds=fold_notes,results=results, europe_only=summary(results,'europe_only'),
        combined=summary(results,'combined'),
        by_continent={c:{n:summary([r for r in results if r['continent']==c],n) for n in ('europe_only','combined')}
                      for c in sorted({g[0] for g in groups})},
        bostanliq_smoke_test=district_results,
        bostanliq_limit='Existing dated local references with matched seasonal features cover fire only. This check does not estimate local precision or performance for all three classes.',
        elapsed_seconds=round(perf_counter()-start,2),
        deployment='None. Mac-only training and validation. This is an experimental seasonal model.')
    args.output_dir.mkdir(parents=True,exist_ok=True)
    output=args.output_dir/'forest-cause-cross-continent-report.json'
    output.write_text(json.dumps(report,indent=2)+'\n')
    joblib.dump(dict(model=final,features=FEATURES),args.output_dir/'forest-cause-cross-continent.joblib',compress=3)
    print('External:',coverage,'regions:',len(groups))
    print('Baseline:',report['europe_only'])
    print('Combined:',report['combined'])
    print('Saved',output)
if __name__=='__main__':
    main()
