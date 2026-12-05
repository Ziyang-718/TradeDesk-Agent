"""Calendar range/separation checks; not a substitute for feature availability."""
from datetime import datetime,timezone

def parse(value):
 if len(value)==10:
  try:return 'date',datetime.strptime(value,'%Y-%m-%d').replace(tzinfo=timezone.utc)
  except ValueError:raise ValueError('invalid calendar date') from None
 try:d=datetime.fromisoformat(value.replace('Z','+00:00'))
 except (ValueError,AttributeError):raise ValueError('invalid preprocessing timestamp') from None
 if d.tzinfo is None:raise ValueError('datetime preprocessing values require timezone')
 return 'timestamp',d.astimezone(timezone.utc)

def describe_time(rows,assignments,axis,time_column,as_of_column):
 if time_column is None:
  if as_of_column is not None:raise ValueError('as_of_column requires time_column')
  return {'time_overlap_checked':False,'feature_availability_checked':False,'reason':'time metadata not supplied'}
 if time_column==as_of_column:raise ValueError('as-of and target time columns must be distinct')
 kinds=set();groups={};origins={}
 for i,r in enumerate(rows):
  if time_column not in r or (as_of_column is not None and as_of_column not in r):raise ValueError('time metadata column absent')
  kind,t=parse(r[time_column]);kinds.add(kind);s=assignments[i];bounds=groups.setdefault(s,[t,t,0]);bounds[0]=min(bounds[0],t);bounds[1]=max(bounds[1],t);bounds[2]+=1
  if as_of_column is not None:
   k,o=parse(r[as_of_column]);kinds.add(k);origins[s]=min(origins.get(s,o),o)
 if len(kinds)>1:raise ValueError('do not mix calendar dates and timestamp precision')
 overlaps={}
 for s,g in groups.items():
  if s!='train' and 'train' in groups:
   train=groups['train'];overlaps[s]=max(train[0],g[0])<=min(train[1],g[1])
   if axis in ('time','both') and train[1]>=origins.get(s,g[0]):raise ValueError('training dates overlap or postdate heldout decision origin')
 return {'split_axis':axis,'time_column':time_column,'as_of_column':as_of_column,'time_overlap_checked':True,'temporal_separation_enforced':axis in ('time','both'),'ranges_by_split':{s:{'min':v[0].isoformat(),'max':v[1].isoformat(),'n':v[2]} for s,v in groups.items()},'range_overlap_with_train':overlaps,'feature_availability_checked':False,'warning':'Target-date separation alone does not prove label release timing or per-feature point-in-time availability; use study_guard.'}

def bound_split_summary(data,splits,axis,time_column,as_of_column=None,entity=None):
 from data_quality import load
 head,rows=load(data);sh,sr=load(splits)
 if sh!=['row','split'] or len(sr)!=len(rows):raise ValueError('split assignment count/schema mismatch')
 assignments={}
 for r in sr:
  i=int(r['row'])
  if i in assignments or not 0<=i<len(rows) or r['split'] not in ('train','validation','test','inference'):raise ValueError('invalid split assignment')
  assignments[i]=r['split']
 if len(assignments)!=len(rows):raise ValueError('incomplete split assignment')
 if axis not in ('entity','time','both'):raise ValueError('split axis required')
 if axis in ('entity','both') and entity is None:raise ValueError('entity column required')
 memberships={}
 if entity:
  if entity not in head:raise ValueError('entity column absent')
  for i,r in enumerate(rows):
   if not r[entity]:raise ValueError('missing entity')
   memberships.setdefault(r[entity],set()).add(assignments[i])
  if axis!='time' and any(len(v)>1 for v in memberships.values()):raise ValueError('entity overlap across splits')
 result=describe_time(rows,assignments,axis,time_column,as_of_column)
 result.update(counts_by_split={s:sum(v==s for v in assignments.values()) for s in set(assignments.values())},entity_overlap_checked=bool(entity),entities_in_multiple_splits=sum(len(v)>1 for v in memberships.values()) if entity else None)
 return result
