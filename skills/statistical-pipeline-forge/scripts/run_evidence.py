#!/usr/bin/env python3
"""Recheck DAG evidence; hashes/receipts detect inconsistency, not hostile edits."""
import argparse,json
from pathlib import Path
from pipeline_contracts import validate_product
from pipeline_engine import fingerprint,load_spec,plan,source_snapshot

def verify_run(root):
 root=Path(root);m=load_spec(root/'manifest.json');spec=load_spec(root/'pipeline.json');planned=plan(spec)
 if m.get('status_source','runner')!='runner':raise ValueError('manual status override is not runner verification')
 if m.get('status')!='succeeded' or m.get('report_status')!='succeeded':raise ValueError('run did not complete successfully')
 if fingerprint(root/'pipeline.json')!=m['pipeline_sha256']:raise ValueError('pipeline configuration changed')
 for name,source in spec.get('sources', {}).items():
  if fingerprint(source_snapshot(root,spec,name))!=source['sha256']:raise ValueError('source evidence changed')
 actual_code={p.relative_to(root).as_posix() for p in (root/'src').rglob('*') if p.is_file() and '__pycache__' not in p.parts}
 if actual_code!=set(m['source_tree_sha256']):raise ValueError('source tree membership changed')
 for name,expected in m['source_tree_sha256'].items():
  if fingerprint(root/name)!=expected:raise ValueError('executed source changed')
 for name,expected in m['orchestrator_sha256'].items():
  if fingerprint(root/'runner'/name)!=expected:raise ValueError('orchestrator evidence changed')
 for name,expected in m['metadata_sha256'].items():
  if fingerprint(root/'metadata'/name)!=expected:raise ValueError('metadata evidence changed')
 declarations=[]
 for stage in spec['stages']:
  rec=m['stages'][stage['id']];folder=root/'stages'/stage['id'];receipt=load_spec(folder/'logs/receipt.json')
  for name,key in [('inputs.json','inputs_file_sha256'),('params.json','params_file_sha256')]:
   if fingerprint(folder/name)!=rec[key]:raise ValueError('stage inputs/parameters changed')
  if rec['status']!='succeeded' or receipt['returncode']!=0 or receipt['timed_out'] or receipt.get('launch_or_capture_error'):raise ValueError('manifest success contradicts subprocess receipt')
  if fingerprint(folder/'logs/receipt.json')!=rec['execution_receipt_sha256']:raise ValueError('execution receipt changed')
  for name,meta in receipt['logs'].items():
   if fingerprint(folder/'logs'/meta['path'])!=meta['sha256']:raise ValueError('private log evidence changed')
  for alias,product in stage['products'].items():
   actual=validate_product(folder/'out',product['path'],product['contract'])
   if actual['sha256']!=rec['products'][alias]['sha256']:raise ValueError('output evidence changed')
   if 'scientific_declaration' in actual:
    declarations.append(dict(stage=stage['id'],product=alias,**actual['scientific_declaration']))
 if sorted(declarations,key=lambda x:(x['stage'],x['product']))!=sorted(m.get('scientific_declarations',[]),key=lambda x:(x['stage'],x['product'])):raise ValueError('scientific declaration summary changed')
 if fingerprint(root/'report.html')!=m['report_sha256']:raise ValueError('report evidence changed')
 if 'study' in spec:
  from study_guard import audit,validate_flow
  if fingerprint(root/'study-audit.json')!=m['study_audit_sha256']:raise ValueError('study audit changed')
  study=spec['study'];protocol=load_spec(root/'metadata/study-protocol.json')
  check=audit(protocol,source_snapshot(root,spec,study['observations']),source_snapshot(root,spec,study['availability']) if study.get('availability') else None)
  if check['status']!='passed':raise ValueError('study audit no longer passes')
  validate_flow(spec,planned)
 return {'status':'verified','run_id':m['run_id'],'scientific_status':m.get('scientific_status','not_evaluated'),'assurance':'Local evidence consistency only; not tamper-proof attestation or scientific certification.'}

def main():
 ap=argparse.ArgumentParser();ap.add_argument('run',type=Path);a=ap.parse_args()
 try:print(json.dumps(verify_run(a.run)));return 0
 except (ValueError,OSError,KeyError) as error:print(json.dumps({'status':'failed','reason':type(error).__name__}));return 2
if __name__=='__main__':raise SystemExit(main())
