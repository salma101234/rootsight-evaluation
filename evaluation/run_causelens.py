"""Evaluate frozen original CauseLens outputs through shared RootSight validators."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
from statistics import mean, stdev
import sys
from time import perf_counter
from adapters.causelens_to_use import generate_causelens_use, build_causelens_use
from transformations.use_to_seg import generate_seg
from evaluation.validators.api import validate_raw, validate_seg, validate_visual


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def probes(raw, use, seg, paths):
    outcomes=[]
    if raw['cand']:
        bad=deepcopy(raw);bad['cand'][0].pop('score',None)
        try:build_causelens_use(bad)
        except ValueError:status='PASS'
        else:status='FAIL'
        outcomes.append({'probe':'missing_required_score','expected':'adapter rejects','status':status})
        bad=deepcopy(use);bad['root_causes'][0]['score']+=1
        r=validate_raw('causelens',raw,bad,paths[0],paths[1],None)
        outcomes.append({'probe':'changed_use_score','expected':'validator detects','status':'PASS' if r['status']['overall_status']!='PASS' else 'FAIL'})
        bad=deepcopy(seg);bad['nodes'][0]['score']=999999
        r=validate_seg(use,bad,paths[1],paths[2],None)
        outcomes.append({'probe':'changed_seg_score','expected':'validator detects','status':'PASS' if r['status']['overall_status']!='PASS' else 'FAIL'})
    empty=deepcopy(raw);empty['cand']=[]
    candidate=build_causelens_use(empty)
    r=validate_raw('causelens',empty,candidate,paths[0],paths[1],None)
    outcomes.append({'probe':'empty_candidates','expected':'valid empty explanation','status':'PASS' if r['status']['overall_status']=='PASS' else 'FAIL'})
    optional=deepcopy(raw)
    for c in optional['cand']:c.pop('path',None)
    candidate=build_causelens_use(optional)
    r=validate_raw('causelens',optional,candidate,paths[0],paths[1],None)
    outcomes.append({'probe':'optional_paths_absent','expected':'valid without path edges','status':'PASS' if r['status']['overall_status']=='PASS' else 'FAIL'})
    return outcomes


def run(source, index, dataset, output, timeline, robustness, warmup=False):
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%fZ')
    payload=source.read_bytes();digest=hashlib.sha256(payload).hexdigest()
    data=json.loads(payload.decode('utf-8-sig'));raw=data['detail'][index-1]
    dataset_key=hashlib.sha256(dataset.encode()).hexdigest()[:16]
    folder=output/dataset_key/digest/f'record_{index:04d}'/stamp
    folder.mkdir(parents=True,exist_ok=False)
    paths=[folder/n for n in ('raw.json','use.json','seg.json')]
    timings={};meta={'method':'CauseLens','dataset':dataset,'record_number':index,'run_id':stamp,
        'source_sha256':digest,'source_path':str(source),'source_mode':'original_saved_results',
        'model_execution_seconds':None,'relative_overhead_percent':None,'warmup':warmup,
        'python_version':sys.version,'platform':platform.platform(),'status':'ERROR','timings_seconds':timings}
    try:
        archive=output/'native_sources'/digest/source.name
        archive.parent.mkdir(parents=True,exist_ok=True)
        archive.write_bytes(payload)
        meta['archived_source']=str(archive);meta['source_bytes']=len(payload)
        save(paths[0],raw);meta['selected_record_bytes']=paths[0].stat().st_size
        t=perf_counter()
        generate_causelens_use(paths[0],paths[1],dataset=dataset,
            scenario_name=f'{dataset}_{digest[:16]}_record_{index:04d}')
        timings['evidence_preparation']=perf_counter()-t
        # The adapter receives one frozen record. Its local record index is one;
        # the original full-file index and digest remain in experiment metadata.
        t=perf_counter();generate_seg(paths[1],paths[2]);timings['explanation_modelling']=perf_counter()-t
        timings['transformation_total']=timings['evidence_preparation']+timings['explanation_modelling']
        use,seg=load(paths[1]),load(paths[2])
        reports=[validate_raw('causelens',raw,use,paths[0],paths[1],timings['evidence_preparation']),
                 validate_seg(use,seg,paths[1],paths[2],timings['explanation_modelling'])]
        for name,report in zip(('raw_to_use','use_to_seg'),reports):save(folder/'validation'/(name+'_validation.json'),report)
        visual={'status':'NOT RUN','reason':'Timeline check disabled'}
        if timeline:
            t=perf_counter();figure=timeline(seg);timings['timeline_figure_preparation']=perf_counter()-t
            timings['measured_processing_total']=timings['transformation_total']+timings['timeline_figure_preparation']
            visual=validate_visual(seg,figure)
            if figure is not None:(folder/'timeline_figure.json').write_text(figure.to_json(),encoding='utf-8')
        save(folder/'validation'/'visual_preparation.json',visual)
        meta['stage_status']={name:r['status']['overall_status'] for name,r in zip(('raw_to_use','use_to_seg'),reports)}
        meta['stage_status']['timeline']=visual['status']
        meta['counts']={'raw_candidates':len(raw['cand']),'use_entities':len(use['entities']),
            'use_relationships':len(use['relationships']),'use_evidence':len(use['evidence']),
            'seg_nodes':len(seg['nodes']),'seg_edges':len(seg['edges']),'seg_evidence':len(seg['evidence_links'])}
        if robustness:
            results=probes(raw,use,seg,paths);save(folder/'validation'/'robustness.json',results)
            meta['robustness_status']='FAIL' if any(x['status']=='FAIL' for x in results) else 'PASS'
        failed=any(r['status']['overall_status']!='PASS' for r in reports) or visual['status']=='FAIL' or meta.get('robustness_status')=='FAIL'
        meta['status']='FAIL' if failed else 'PASS' if visual['status']=='PASS' else 'TRANSFORMATIONS PASS'
    except Exception as error:meta['error']=f'{type(error).__name__}: {error}'
    finally:
        meta['artifacts']={str(p.relative_to(folder)):{'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size} for p in folder.rglob('*') if p.is_file()}
        save(folder/'metadata.json',meta)
    print(meta['status'],folder)
    return {'folder':str(folder),**meta}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw',type=Path,required=True,help='Full original rca_alpha result JSON')
    select=parser.add_mutually_exclusive_group();select.add_argument('--record',type=int,default=1);select.add_argument('--all-records',action='store_true')
    parser.add_argument('--dataset',default='aiops_2022');parser.add_argument('--repeat',type=int,default=1)
    parser.add_argument('--warmup',type=int,default=0);parser.add_argument('--robustness',action='store_true')
    parser.add_argument('--skip-timeline',action='store_true');parser.add_argument('--output-dir',type=Path,default=Path('evaluation/experiments/causelens_original'))
    args=parser.parse_args();data=load(args.raw)
    if not isinstance(data,dict) or not isinstance(data.get('detail'),list) or not data['detail']:parser.error('Expected full result JSON with nonempty detail list')
    if args.repeat<1 or args.warmup<0 or not args.dataset.strip():parser.error('Invalid repetition count, warmup count or dataset')
    indices=range(1,len(data['detail'])+1) if args.all_records else [args.record]
    if any(i<1 or i>len(data['detail']) for i in indices):parser.error('Record number outside available range')
    timeline=None
    if not args.skip_timeline:
        from visualisation.visual_analytics import VisualAnalyticsLayer
        timeline=VisualAnalyticsLayer.build_timeline_figure
    cases=[]
    for index in indices:
        warmups=[run(args.raw.resolve(),index,args.dataset,args.output_dir,timeline,False,True) for _ in range(args.warmup)]
        runs=[run(args.raw.resolve(),index,args.dataset,args.output_dir,timeline,args.robustness and j==0) for j in range(args.repeat)]
        successful=[r for r in runs if r['status'] in ('PASS','TRANSFORMATIONS PASS')]
        keys=sorted({key for r in successful for key in r['timings_seconds']})
        stats={}
        for key in keys:
            values=[r['timings_seconds'][key] for r in successful if key in r['timings_seconds']]
            stats[key]={'n':len(values),'mean':mean(values),'sample_sd':stdev(values) if len(values)>1 else None}
        cases.append({'record_number':index,'runs':runs,'warmups':warmups,'successful_timings_seconds':stats})
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%fZ')
    path=args.output_dir/'causelens_batches'/(stamp+'.json')
    save(path,{'dataset':args.dataset,'cases':cases,'timing_boundary':'Adaptation reads a frozen selected record and writes USE. SEG includes JSON I/O. Source archiving, selection, validation and reports excluded. Timeline figure builder only, not whole UI.'})
    print('Batch summary:',path)
    return int(any(r['status'] in ('FAIL','ERROR') for c in cases for r in c['runs']+c['warmups']))


if __name__=='__main__':raise SystemExit(main())
