#!/usr/bin/env python3
"""Prediction protocol and point-in-time metadata checks. Standard library only.

Metadata is a trusted declaration, not proof of historical publication or an OS
sandbox. This module never reads outcome values and does not select models.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,math,re
from datetime import datetime,timezone
from pathlib import Path

MAX_ROWS=500000
MAX_JSON_BYTES=1024*1024
TASKS={'spatial_interpolation','nowcast','forecast','spatiotemporal_forecast'}
FORECAST={'forecast','spatiotemporal_forecast'}
TEMPORAL=FORECAST|{'nowcast'}
SPLITS={'train','validation','test'}
ACCESS={'public','development','final-labels','mixed-labels'}
ROLES={'prepare','split','fit','select','evaluate','report'}

def checksum(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
 return h.hexdigest()

def load_json(path):
 p=Path(path)
 if p.stat().st_size>MAX_JSON_BYTES:raise ValueError('study JSON exceeds 1 MiB')
 def pairs(items):
  result={}
  for k,v in items:
   if k in result:raise ValueError('duplicate study JSON key')
   result[k]=v
  return result
 return json.loads(p.read_text(encoding='utf-8-sig'),object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite study JSON')))

def fields(obj,required,optional=()):
 if not isinstance(obj,dict) or not set(required)<=set(obj) or set(obj)-set(required)-set(optional):raise ValueError('invalid study fields')

def text(value):
 if not isinstance(value,str) or not value.strip() or re.match(r'^(REPLACE|TODO|TBD)(?:\b|:)',value.strip(),re.I):raise ValueError('unresolved study text')

def number(value,nonnegative=True):
 if type(value) not in (int,float):raise ValueError('invalid study numeric value')
 try:finite=math.isfinite(value)
 except OverflowError:finite=False
 if not finite or (nonnegative and value<0):raise ValueError('invalid study numeric value')

def timestamp(value):
 text(value)
 try:d=datetime.fromisoformat(value.replace('Z','+00:00'))
 except ValueError as e:raise ValueError('invalid ISO timestamp') from e
 if d.tzinfo is None:raise ValueError('timezone-aware timestamp required')
 return d.astimezone(timezone.utc)

def validate_protocol(p):
 fields(p,{'schema_version','task','question','target','observation_unit','split','availability_policy','vintage_policy','features','primary_metrics','baseline','assumptions','scope','fold_cutoffs'})
 if type(p['schema_version']) is not int or p['schema_version']!=1 or p['task'] not in TASKS:raise ValueError('unsupported prediction protocol')
 for k in ['question','observation_unit','baseline','scope']:text(p[k])
 fields(p['target'],{'name','unit','horizon_seconds'})
 text(p['target']['name']);text(p['target']['unit']);number(p['target']['horizon_seconds'])
 if p['task'] in FORECAST and p['target']['horizon_seconds']<=0:raise ValueError('forecast requires positive horizon')
 if p['task']=='nowcast' and p['target']['horizon_seconds']!=0:raise ValueError('nowcast requires zero future horizon')
 fields(p['split'],{'scheme','entity_column','time_column'})
 for k in ['entity_column','time_column']:text(p['split'][k])
 if p['split']['scheme'] not in {'group','spatial_block','rolling_time','space_time'}:raise ValueError('unsupported prediction split')
 if p['task'] in TEMPORAL and p['split']['scheme'] not in {'rolling_time','space_time'}:raise ValueError('forecast requires temporal split')
 if p['task']=='spatiotemporal_forecast' and p['split']['scheme']!='space_time':raise ValueError('unseen-place forecast requires space_time split')
 if p['task']=='spatial_interpolation' and p['split']['scheme'] not in {'group','spatial_block','space_time'}:raise ValueError('spatial interpolation requires group/block split')
 if p['availability_policy'] not in {'as_of','retrospective'} or p['vintage_policy'] not in {'as_released','latest_revised','unknown'}:raise ValueError('invalid availability policy')
 if p['task']!='spatial_interpolation' and (p['availability_policy']!='as_of' or p['vintage_policy']!='as_released'):raise ValueError('operational prediction requires as_of/as_released; latest revised snapshot is retrospective only')
 if not isinstance(p['assumptions'],list) or not p['assumptions']:raise ValueError('assumptions required')
 for v in p['assumptions']:text(v)
 if not isinstance(p['primary_metrics'],list) or not p['primary_metrics']:raise ValueError('metrics required')
 names=[]
 for v in p['primary_metrics']:
  fields(v,{'name','unit'});text(v['name']);text(v['unit']);names.append(v['name'])
 if len(set(names))!=len(names):raise ValueError('duplicate metric')
 if not isinstance(p['fold_cutoffs'],dict) or len(p['fold_cutoffs'])>10000:raise ValueError('invalid fold cutoffs')
 for k,v in p['fold_cutoffs'].items():text(k);timestamp(v)
 if p['task'] in TEMPORAL and not p['fold_cutoffs']:raise ValueError('forecast fold cutoffs required')
 if not isinstance(p['features'],list) or not 1<=len(p['features'])<=1000:raise ValueError('features required')
 names=[]
 for f in p['features']:
  fields(f,{'name','kind','lag_seconds','future_window_seconds','uses_labels'});text(f['name']);names.append(f['name'])
  if f['name']==p['target']['name']:raise ValueError('target cannot be its own feature')
  if f['kind'] not in {'observed','known_ahead'} or type(f['uses_labels']) is not bool:raise ValueError('invalid feature kind/label declaration')
  number(f['lag_seconds'],False);number(f['future_window_seconds'])
  if f['kind']=='known_ahead' and f['uses_labels']:raise ValueError('future labels cannot be known-ahead covariates')
  if p['availability_policy']=='as_of' and f['kind']=='observed' and (f['lag_seconds']<0 or f['future_window_seconds']>0):raise ValueError('observed feature uses future lag/window')
 if len(set(names))!=len(names):raise ValueError('duplicate feature')
 return p

def rows(path,required):
 with Path(path).open(newline='',encoding='utf-8-sig') as f:
  reader=csv.DictReader(f,strict=True);head=reader.fieldnames
  if not head or any(not h for h in head) or len(set(head))!=len(head) or not set(required)<=set(head):raise ValueError('invalid study CSV header')
  for i,r in enumerate(reader,1):
   if i>MAX_ROWS:raise ValueError('study CSV row budget exceeded; partition the audit explicitly')
   if None in r or any(v is None for v in r.values()):raise ValueError('ragged study CSV')
   yield r

def audit(p,observations,availability=None):
 validate_protocol(p)
 obs={};groups={};blocks={};folds={};training_labels={};validation_origins={};counts={s:0 for s in SPLITS};cutoffs={k:timestamp(v) for k,v in p['fold_cutoffs'].items()}
 grouped=p['split']['scheme'] in {'group','spatial_block','space_time'}
 for r in rows(observations,{'prediction_id','entity_id','split','fold','prediction_at','target_start','target_end','label_available_at'}):
  for k in ['prediction_id','entity_id','fold']:text(r[k])
  key=r['prediction_id'];s=r['split'];fold=r['fold']
  if key in obs or s not in SPLITS:raise ValueError('duplicate prediction_id or unknown split')
  origin=timestamp(r['prediction_at']);start=timestamp(r['target_start']);end=timestamp(r['target_end']);label=timestamp(r['label_available_at'])
  if start>end or label<end:raise ValueError('invalid target interval or premature label availability')
  if grouped:
   g=(fold,r['entity_id']);previous=groups.setdefault(g,s)
   if previous!=s:raise ValueError('entity overlaps prediction splits within fold')
  if p['split']['scheme']=='spatial_block':
   text(r.get('block_id'));block=(fold,r['block_id'])
   if blocks.setdefault(block,s)!=s:raise ValueError('spatial block overlaps splits')
  if p['task'] in TEMPORAL:
   if fold not in cutoffs:raise ValueError('fold cutoff absent')
   cutoff=cutoffs[fold]
   if s in {'train','validation'} and (end>cutoff or label>cutoff):raise ValueError('training label or validation label unavailable at fold cutoff')
   if s=='train':training_labels.setdefault(fold,[]).append(label)
   if s=='validation':validation_origins.setdefault(fold,[]).append(origin)
   if s=='test' and origin!=cutoff:raise ValueError('test prediction origin differs from cutoff')
   if s=='test' and p['task'] in FORECAST and (start<origin or (end-origin).total_seconds()!=p['target']['horizon_seconds']):raise ValueError('forecast target/cutoff/horizon mismatch')
   if s=='train' and origin>cutoff:raise ValueError('future training origin')
  if p['task']=='nowcast' and end>origin:raise ValueError('nowcast target ends after prediction origin')
  obs[key]=(origin,s);counts[s]+=1;folds.setdefault(fold,set()).add(s)
 for fold,origins in validation_origins.items():
  if max(training_labels.get(fold,[]),default=datetime.min.replace(tzinfo=timezone.utc))>min(origins):raise ValueError('training labels postdate validation prediction origin')
 if not obs or not counts['train'] or not counts['test']:raise ValueError('train and final test metadata required')
 if any(not {'train','test'}<=s for s in folds.values()):raise ValueError('each fold requires train and final test metadata')
 required={f['name']:f for f in p['features']};seen=set()
 if availability is None:
  if p['availability_policy']=='as_of':raise ValueError('as_of feature availability ledger required')
 else:
  for r in rows(availability,{'prediction_id','feature','feature_time','available_at','vintage_at','label_source_split'}):
   key=r['prediction_id'];feature=r['feature'];pair=(key,feature)
   if key not in obs or feature not in required or pair in seen:raise ValueError('unknown or duplicate feature availability row')
   seen.add(pair);origin=obs[key][0];available=timestamp(r['available_at']);vintage=timestamp(r['vintage_at']);event=timestamp(r['feature_time'])
   if p['availability_policy']=='as_of':
    f=required[feature]
    if f['kind']=='observed' and (origin-event).total_seconds()<f['lag_seconds']:raise ValueError('observed feature time violates declared lag')
    if f['kind']=='observed' and available<event:raise ValueError('observed feature available before observation')
    if available>origin:raise ValueError('feature available after prediction origin')
    if vintage>origin:raise ValueError('feature vintage revised after prediction origin')
   source=r['label_source_split'];expected={'train'} if required[feature]['uses_labels'] else {'none'}
   if source not in expected:raise ValueError('forbidden or undeclared feature label source')
  if len(seen)!=len(obs)*len(required):raise ValueError('feature availability coverage incomplete')
 return {'schema_version':1,'status':'passed','task':p['task'],'observations':len(obs),'counts':counts,'folds':len(folds),'entity_overlap_checked':grouped,'temporal_separation_enforced':p['task'] in TEMPORAL,'feature_availability_checked':p['availability_policy']=='as_of','availability_policy':p['availability_policy'],'vintage_policy':p['vintage_policy'],'observations_sha256':checksum(observations),'availability_sha256':checksum(availability) if availability else None,'assurance':'Checks trusted metadata only; no historical publication certification, causal validation, or OS isolation.'}

def validate_flow(spec,planned):
 """Check declared label access transitively; never claim filesystem isolation."""
 sources=spec['sources'];outputs={};ancestors={};roles={s['id']:s.get('role') for s in spec['stages']}
 if 'fit' not in roles.values() or 'evaluate' not in roles.values():raise ValueError('prediction study requires fit and evaluate stages')
 paths={}
 for source in sources.values():
  previous=paths.setdefault(source['path'],source.get('access'))
  if previous!=source.get('access'):raise ValueError('one source path cannot have conflicting access classes')
 for s in sources.values():
  if s.get('access') not in ACCESS:raise ValueError('study sources require explicit access class')
 for name in planned['order']:
  stage=next(s for s in spec['stages'] if s['id']==name);role=stage.get('role')
  if role not in ROLES:raise ValueError('study stage requires explicit role')
  upstream=set(stage.get('needs',[]))
  ancestors[name]=upstream|set().union(*(ancestors[n] for n in upstream)) if upstream else set()
  upstream_roles={roles[n] for n in ancestors[name]}
  if role=='select' and 'fit' not in upstream_roles:raise ValueError('model selection must follow fitting')
  if role=='evaluate' and ('fit' not in upstream_roles or ('select' in roles.values() and 'select' not in upstream_roles)):raise ValueError('final evaluation must follow fitting and declared selection')
  inherited=set()
  for ref in stage.get('inputs',{}).values():inherited.add(sources[ref['source']]['access'] if 'source' in ref else outputs[(ref['stage'],ref['product'])])
  if role in {'fit','select'} and inherited & {'final-labels','mixed-labels'}:raise ValueError('fit/select cannot consume final or mixed labels')
  if role=='prepare' and 'final-labels' in inherited:raise ValueError('final labels may only enter split/evaluate/report')
  for alias,product in stage['products'].items():
   access=product.get('access')
   if access not in ACCESS:raise ValueError('study products require explicit access class')
   # Only a declared split stage can separate a mixed-label table.
   if role=='evaluate' and access!='final-labels':raise ValueError('evaluation outputs must remain final-labels')
   if role!='split':
    if 'mixed-labels' in inherited and access!='mixed-labels':raise ValueError('mixed-label lineage cannot be downgraded')
    if 'final-labels' in inherited and access!='final-labels':raise ValueError('final-label lineage cannot be downgraded')
    if 'development' in inherited and access=='public':raise ValueError('development lineage cannot become public')
   outputs[(name,alias)]=access
 return {'status':'passed','boundary':'declared input delivery and lineage; trusted scripts can still access host files'}

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--protocol',type=Path,required=True);ap.add_argument('--observations',type=Path,required=True);ap.add_argument('--availability',type=Path);ap.add_argument('--output',type=Path,required=True);a=ap.parse_args()
 p=load_json(a.protocol)
 try:r=audit(p,a.observations,a.availability);r['protocol_sha256']=checksum(a.protocol)
 except (ValueError,csv.Error) as e:
  # Reasons contain contract names, never raw observation values.
  r={'status':'failed','reason':str(e)};a.output.write_text(json.dumps(r,indent=2));return 2
 a.output.write_text(json.dumps(r,indent=2));return 0
if __name__=='__main__':raise SystemExit(main())
