"""Plan completeness and human-readable claim boundaries; no scientific certification."""
from __future__ import annotations
import csv,html,json,re
from collections import defaultdict
from pathlib import Path
from study_guard import load_json,timestamp

LEGACY_REQUIRED=('task_type','question','estimand_or_prediction_target','observation_unit','population_and_time_window','split_and_tuning_plan','primary_metrics_with_units','baseline','data_sources','data_dictionary','missingness_and_bias_plan','target_unit','split_axis','granularity_rationale','conclusion_scope')

def declared(value):
 if isinstance(value,str):return bool(value.strip()) and not re.match(r'^(REPLACE|TODO|TBD)(?:\b|:)',value.strip(),re.I)
 if isinstance(value,list):return bool(value) and all(declared(v) for v in value)
 if isinstance(value,dict):return bool(value) and all(declared(v) for v in value.values())
 return value is not None

def inspect_plan(path):
 try:p=load_json(path)
 except (OSError,ValueError):return {'plan_declared':False,'missing_fields':['analysis-plan.json'],'context':{},'warning':'分析计划：未声明或不可解析；执行成功不证明统计目标成立。'}
 if not isinstance(p,dict):return {'plan_declared':False,'missing_fields':['plan object'],'context':{},'warning':'分析计划：未声明。'}
 if p.get('task') in {'forecast','nowcast','spatial_interpolation','spatiotemporal_forecast'}:
  required=('task','question','target','observation_unit','split','primary_metrics','baseline','scope');target=p.get('target',{});split=p.get('split',{})
  context={'estimand':target.get('name') if isinstance(target,dict) else None,'unit':target.get('unit') if isinstance(target,dict) else None,'task':p.get('task'),'observation_unit':p.get('observation_unit'),'split_axis':{'group':'entity','spatial_block':'entity','rolling_time':'time','space_time':'both'}.get(split.get('scheme')) if isinstance(split,dict) else None,'time_window':p.get('fold_cutoffs'),'scope':p.get('scope')}
 else:
  required=LEGACY_REQUIRED
  context={'estimand':p.get('estimand_or_prediction_target',p.get('target')),'unit':p.get('target_unit'),'task':p.get('task_type',p.get('task')),'observation_unit':p.get('observation_unit',p.get('unit')),'split_axis':p.get('split_axis'),'time_window':p.get('population_and_time_window',p.get('time_window')),'scope':p.get('conclusion_scope')}
 missing=[k for k in required if not declared(p.get(k))]
 return {'plan_declared':not missing,'missing_fields':missing,'context':{k:v if declared(v) else None for k,v in context.items()},'warning':None if not missing else '分析计划未完整声明；请勿将执行成功解释为统计验证通过。'}

def split_ranges(path):
 """Summaries of canonical study metadata, never outcome values."""
 groups={};n=defaultdict(int)
 with Path(path).open(newline='',encoding='utf-8-sig') as f:
  for r in csv.DictReader(f,strict=True):
   split=r['split'];n[split]+=1;columns=groups.setdefault(split,{})
   for key in ('prediction_at','target_start','target_end','label_available_at'):
    value=timestamp(r[key]);bounds=columns.setdefault(key,[value,value]);bounds[0]=min(bounds[0],value);bounds[1]=max(bounds[1],value)
 result={s:{'n':n[s],**{k:{'min':v[0].isoformat(),'max':v[1].isoformat()} for k,v in columns.items()}} for s,columns in groups.items()}
 overlaps={}
 if 'train' in result:
  a=groups['train']['target_start'];b=groups['train']['target_end']
  for s in ('validation','test'):
   if s in result:overlaps[s]=max(a[0],groups[s]['target_start'][0])<=min(b[1],groups[s]['target_end'][1])
 return {'ranges_by_split':result,'pooled_target_range_overlap_with_train':overlaps,'time_overlap_checked':True,'meaning':'Range overlap is reported, not automatically called leakage; forecast acceptance is determined per fold by study_guard.'}

def boundary_html(plan,summary=None,counts=None):
 ctx=dict(plan.get('context',{}))
 if summary and ctx.get('split_axis') is None:ctx['split_axis']=summary.get('split_axis')
 labels=[('估计目标','estimand'),('任务类型','task'),('观测单位','observation_unit'),('目标单位','unit'),('切分轴','split_axis'),('声明时间窗','time_window'),('结论范围','scope')]
 def fmt(v):return json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else str(v)
 rows=''.join('<tr><th>'+label+'</th><td>'+html.escape(fmt(ctx.get(key)))+'</td></tr>' if ctx.get(key) is not None else '<tr><th>'+label+'</th><td><strong>未声明</strong></td></tr>' for label,key in labels)
 warning='<p role="alert"><strong>分析计划未完整声明：'+html.escape(', '.join(plan.get('missing_fields',[])))+'。执行成功不等于统计验证通过。</strong></p>' if not plan.get('plan_declared') else '<p>分析计划字段已声明；字段完整不代表假设成立。</p>'
 details='<p>实际切分时间范围：未记录；不能据此主张时间外推。</p>' if not summary else '<h3>实际切分时间范围</h3><pre>'+html.escape(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre>'
 if not counts and not summary:details+='<p>样本数 n：未记录</p>'
 if counts:details+='<p>样本数 n：'+html.escape(json.dumps(counts,ensure_ascii=False))+'</p>'
 return '<section aria-label="Analysis boundary"><h2>估计目标与结论边界</h2>'+warning+'<table>'+rows+'</table>'+details+'</section>'
