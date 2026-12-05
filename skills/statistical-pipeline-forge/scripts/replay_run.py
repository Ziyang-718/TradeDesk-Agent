"""Replay archived code/data as a NEW run; never pretend secrets/env were saved."""
import copy,json,re,shutil,uuid
from pathlib import Path
from types import SimpleNamespace
from pipeline_engine import execute,fingerprint,load_spec,local_file,source_snapshot

def replay(project,config,args):
 import statforge as sf
 rid=getattr(args,'run_id',None)
 if not isinstance(rid,str) or not re.fullmatch(r'\d{8}T\d{6}Z-[a-f0-9]{12}',rid):raise ValueError('valid run-id required')
 old=project/'runs'/rid
 if old.is_symlink():raise ValueError('replay run must be local')
 manifest=load_spec(local_file(old,'manifest.json'))
 for name,sha in manifest.get('metadata_sha256',{}).items():
  if fingerprint(local_file(old,'metadata/'+name))!=sha:raise ValueError('archived metadata changed')
 clone=project/'replays'/('replay-'+uuid.uuid4().hex);clone.mkdir(parents=True);(clone/'runs').mkdir();(clone/'src').mkdir()
 def cp(source,relative):
  from pipeline_engine import relative_path
  dest=clone/relative_path(relative);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,dest);return dest
 for name in manifest.get('metadata_sha256',{}):
  if name!='study-protocol.json':cp(local_file(old,'metadata/'+name),name)
 (clone/'.env').write_text('');(clone/'.env').chmod(0o600)
 is_dag=(old/'pipeline.json').is_file()
 if is_dag:
  spec=load_spec(local_file(old,'pipeline.json'))
  if fingerprint(old/'pipeline.json')!=manifest['pipeline_sha256']:raise ValueError('archived pipeline changed')
  for name,source in spec['sources'].items():
   file=source_snapshot(old,spec,name)
   if fingerprint(file)!=source['sha256']:raise ValueError('archived source changed')
   cp(file,source['path'])
  for name,sha in manifest['source_tree_sha256'].items():
   file=local_file(old,name)
   if fingerprint(file)!=sha:raise ValueError('archived code changed')
   cp(file,name)
  if 'study' in spec:cp(local_file(old,'metadata/study-protocol.json'),spec['study']['protocol'])
  result=execute(clone,spec,args,sf.env_for(project,config),config['id'])
 else:
  frozen=load_spec(local_file(old,'metadata/experiment.json'));provenance=load_spec(local_file(old,'metadata/data-sources.json'));source=local_file(old,'input'+Path(provenance['path']).suffix.lower())
  if fingerprint(source)!=manifest['input_sha256']:raise ValueError('archived primary input changed')
  cp(source,provenance['path'])
  if frozen['mode']=='research':
   for name,sha in manifest['source_tree_sha256'].items():
    file=local_file(old,'src/'+name)
    if fingerprint(file)!=sha:raise ValueError('archived code changed')
    cp(file,'src/'+name)
  else:
   code='pipeline.py' if frozen['engine']=='python' else 'pipeline.R';file=local_file(old,code)
   if fingerprint(file)!=manifest['code_sha256']:raise ValueError('archived code changed')
   cp(file,'src/'+code)
  for value,aux in manifest.get('auxiliary_sources',{}).items():
   file=local_file(old,'auxiliary/'+aux['snapshot_name'])
   if fingerprint(file)!=aux['sha256']:raise ValueError('archived auxiliary input changed')
   cp(file,value)
  if provenance.get('split_metadata'):cp(local_file(old,'metadata/split-assignment.csv'),provenance['split_metadata']['path'])
  saved=manifest.get('runtime_executable');options=copy.copy(args)
  if saved and not getattr(args,'python',None) and frozen['engine']=='python':
   if not Path(saved).is_file():raise ValueError('original interpreter unavailable; explicitly select --python')
   options.python=saved
  result=sf.run(clone,frozen,options,environment=sf.env_for(project,config))
 new=Path(result['path']);m=load_spec(new/'manifest.json');provenance={'run_id':rid,'archived_code_data':True,'environment':'current project allowlist and .env; values not archived','environment_recreated':False,'runner':'current installed runner, not a restored historic environment'};m['replay']=provenance;sf.write(new/'manifest.json',m);result['replay']=provenance
 return result
