"""Bounded private subprocess logs. Never put raw output in manifest/report."""
from __future__ import annotations
import hashlib,json,os,signal,subprocess,threading,time
from pathlib import Path

MAX_LOG_BYTES=1024*1024

def run_logged(command,*,cwd,env,timeout,log_dir):
 log_dir=Path(log_dir);log_dir.mkdir(mode=0o700,parents=True,exist_ok=False)
 state={};errors=[]
 def drain(stream,name):
  total=0;written=0;path=log_dir/(name+'.log');digest=hashlib.sha256()
  try:
   fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
   with os.fdopen(fd,'wb') as output:
    while True:
     block=stream.read1(65536)
     if not block:break
     total+=len(block);keep=block[:max(0,MAX_LOG_BYTES-written)]
     if keep:output.write(keep);digest.update(keep);written+=len(keep)
   state[name]={'path':path.name,'sha256':digest.hexdigest(),'bytes_saved':written,'bytes_seen':total,'truncated':total>written}
  except Exception as e:errors.append(type(e).__name__)
  finally:stream.close()
 started=time.time();receipt={'schema_version':1,'started':started,'returncode':None,'timed_out':False,'logs_private':True}
 process=None;threads=[]
 try:
  process=subprocess.Popen(command,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=(os.name=='posix'))
  for stream,name in [(process.stdout,'stdout'),(process.stderr,'stderr')]:
   thread=threading.Thread(target=drain,args=(stream,name),daemon=True);thread.start();threads.append(thread)
  try:receipt['returncode']=process.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   receipt['timed_out']=True
   if os.name=='posix':os.killpg(process.pid,signal.SIGKILL)
   else:process.kill()
   receipt['returncode']=process.wait()
  for thread in threads:thread.join(2)
  if any(t.is_alive() for t in threads):
   if os.name=='posix':
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
   for thread in threads:thread.join(2)
  if errors or any(t.is_alive() for t in threads):raise ValueError('private log capture failed')
 except Exception as error:
  receipt['launch_or_capture_error']=type(error).__name__
  raise
 finally:
  receipt.update(ended=time.time(),logs=state)
  path=log_dir/'receipt.json';fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'w') as f:json.dump(receipt,f,indent=2,allow_nan=False)
 if receipt['timed_out']:raise subprocess.TimeoutExpired(command,timeout)
 return subprocess.CompletedProcess(command,receipt['returncode'])
