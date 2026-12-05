"""Explicit local auxiliary provenance for the legacy batch adapter."""
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
from streaming_profile import digest
from study_guard import load_json

def local(root,value):
 if not isinstance(value,str) or '\\' in value:raise ValueError('auxiliary path must be relative POSIX')
 p=Path(value)
 if p.is_absolute() or '..' in p.parts or p==Path('.'):raise ValueError('invalid auxiliary path')
 q=Path(root)/p
 if any(part.is_symlink() for part in [q,*q.parents] if part.is_relative_to(root)) or not q.is_file():raise ValueError('regular auxiliary file required')
 return q

def register(root,paths,metadata=None):
 records=[];descriptions={}
 if metadata is not None:
  doc=load_json(local(root,metadata))
  if not isinstance(doc,dict) or set(doc)!={'sources'} or not isinstance(doc['sources'],list):raise ValueError('invalid auxiliary metadata')
  for item in doc['sources']:
   if not isinstance(item,dict) or not {'path','uri','license','version'}<=set(item) or set(item)-{'path','uri','license','version'} or not all(isinstance(v,str) and v for v in item.values()):raise ValueError('auxiliary metadata requires path/uri/license/version')
   if item['path'] in descriptions:raise ValueError('duplicate auxiliary metadata path')
   descriptions[item['path']]=item
 if not isinstance(paths,list) or len(set(paths))!=len(paths) or len(paths)>32:raise ValueError('unique bounded auxiliary paths required')
 if set(descriptions)-set(paths):raise ValueError('metadata has undeclared auxiliary path')
 for value in paths:
  path=local(root,value);record=dict(descriptions.get(value,{'path':value,'uri':'unknown','license':'unknown','version':'unknown'}));uri=urlsplit(record['uri'])
  if uri.scheme and uri.hostname:record['uri']=urlunsplit((uri.scheme,uri.hostname+((':'+str(uri.port)) if uri.port else ''),uri.path,'',''))
  record['sha256']=digest(path);records.append(record)
 return records

def snapshot(root,records,destination):
 import shutil
 result={}
 for i,r in enumerate(records):
  source=local(root,r['path'])
  if digest(source)!=r['sha256']:raise ValueError('auxiliary fingerprint mismatch')
  destination.mkdir(exist_ok=True);target=destination/(str(i)+'-'+source.name);shutil.copyfile(source,target);target.chmod(0o444)
  if digest(target)!=r['sha256']:raise ValueError('auxiliary changed during snapshot')
  result[r['path']]={**r,'snapshot_path':str(target),'snapshot_name':target.name}
 return result
