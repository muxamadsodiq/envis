"""Test mountain-event augmentation on the locked European cause folds."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import platform
from time import perf_counter

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from ml.cause_features import CLASSES
from ml.cause_country_holdout import CountryHoldout
from ml.train_causes import FIRE_SIGNAL, SPECTRAL, matrix

HERE = Path(__file__).resolve().parent
ARTIFACTS = HERE / 'artifacts'
DATA = HERE / 'data' / 'mountain-causes'


def distance(new, old):
    lat,lon=np.deg2rad(np.array([(r['latitude'],r['longitude']) for r in new])).T
    old_lat,old_lon=old.T
    hav=(np.sin((lat[:,None]-old_lat)/2)**2 + np.cos(lat[:,None])*np.cos(old_lat)*
         np.sin((lon[:,None]-old_lon)/2)**2)
    return 12742*np.arcsin(np.sqrt(np.clip(hav,0,1)))


def counts(rows):
    return Counter({(r['authority'],r['source_event'],r['label']):r['label'] for r in rows}.values())


def scenario(audit, outside, features, local):
    new_distance=distance(outside,audit.geometry)
    new_country=np.array([r['country'] for r in outside]); new_label=np.array([r['label'] for r in outside]); new_matrix=matrix(outside,features)
    new_groups=[(r['authority'],r['source_event'],r['label']) for r in outside]
    old_matrix=matrix(audit.rows,features)
    baseline=np.zeros((len(audit.rows),len(CLASSES)))
    augmented=np.zeros_like(baseline)
    folds={}
    for country in sorted(set(audit.country)):
        test=np.flatnonzero(audit.country==country)
        train=audit.purged(np.flatnonzero(audit.country!=country),test)
        assert not set(audit.event_ids[train]) & set(audit.event_ids[test])
        excluded={new_groups[j] for j in np.flatnonzero((new_country==country) | (new_distance[:,test].min(axis=1)<=50))}
        more=np.array([i for i,g in enumerate(new_groups) if g not in excluded],dtype=int)
        selected=Counter(new_groups[j] for j in more)
        extra_weight=[1.0/selected[new_groups[j]] for j in more]
        old=audit.estimator().fit(old_matrix[train],audit.label[train],sample_weight=audit.weight[train])
        new=audit.estimator().fit(np.concatenate((old_matrix[train],new_matrix[more])),
                np.concatenate((audit.label[train],new_label[more])),
                sample_weight=np.concatenate((audit.weight[train],extra_weight)))
        assert tuple(old.classes_)==tuple(new.classes_)==CLASSES
        baseline[test]=old.predict_proba(old_matrix[test]); augmented[test]=new.predict_proba(old_matrix[test])
        folds[country]=dict(n=len(test),additional_rows=len(more),additional_events=len(selected))
    holdout=np.arange(len(audit.rows))
    scored={}
    for name, estimates in [('old',baseline),('augmented',augmented)]:
        result=audit.event_scores(holdout,estimates)
        n=sum(r['reference_count'] for r in result.values())
        scored[name]=dict(event_count=n, class_metrics=result,macro_f1=audit.macro_f1(result),
                          accuracy=sum(r['true_positive'] for r in result.values())/n)
    totals=Counter(new_groups)
    old_full=audit.estimator().fit(old_matrix,audit.label,sample_weight=audit.weight)
    new_full=audit.estimator().fit(np.concatenate((old_matrix,new_matrix)),np.concatenate((audit.label,new_label)),
            sample_weight=np.concatenate((audit.weight,[1.0/totals[g] for g in new_groups])))
    old,new=[model.predict(matrix(local,features)) for model in (old_full,new_full)]
    scored.update(folds=folds,features=features,added_event_counts=dict(counts(outside)),added_rows=len(outside),
                  bo_stonliq_fire_checks=[dict(id=row['id'],reference=row['reference_label'],old=str(a),augmented=str(b))
                  for row,a,b in zip(local,old,new,strict=True)])
    return new_full,scored


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument('--disfor', type=Path, default=DATA / 'disfor-near-firms.json.gz')
    p.add_argument('--reference', type=Path, default=ARTIFACTS / 'forest-cause-mountain-report.json')
    p.add_argument('--fire-checks', type=Path, default=DATA / 'bostanliq-fire-checks.json')
    p.add_argument('--out', type=Path, default=Path('run/mountain-cause-reproduction'))
    args=p.parse_args()
    start=perf_counter()
    audit = CountryHoldout(args.disfor)
    outside = json.loads(args.reference.read_text())['added_rows']
    local = json.loads(args.fire_checks.read_text())
    covered=[r for r in outside if r.get('firms_available')]
    args.out.mkdir(parents=True,exist_ok=True)
    scores={}
    with threadpool_limits(limits=2):
        for key, data, features in (('spectral_only',outside,SPECTRAL),
                                    ('spectral_and_firms',covered,(*SPECTRAL,FIRE_SIGNAL))):
            if not {'logging','natural_degradation'} <= counts(data).keys():
                print(key, 'missing one augmented class with usable data',flush=True)
                continue
            model, outcome=scenario(audit,data,features,local)
            scores[key]=outcome
            joblib.dump(dict(model=model,features=features),args.out/f'{key}.joblib',compress=3)
            print(key,outcome['added_event_counts'],[(k,v['macro_f1']) for k,v in outcome.items() if k in ('old','augmented')],flush=True)
    if not scores:
        raise SystemExit('Both requested classes need paired observations to fit a comparison')
    report=dict(host=platform.platform(),seconds=round(perf_counter()-start,2),countries=len(set(audit.country)),
                method='Same fixed ExtraTrees model, country holdouts, original fitted features and event weights. 50 km and event purge. Addition only changes training rows.',
                preprocessing='At least two cloud-screened Sentinel-2 dates before and after the recorded interval, same tile and relative orbit. No radiometric offset applied twice.',
                qualification='European holdouts compare training variants. The two Bo‘stonliq fire checks cover one reference class.',
                added_rows=outside,results=scores)
    (args.out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    main()
