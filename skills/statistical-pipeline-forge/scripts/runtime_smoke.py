"""Opt-in actual child-process checks; private logs, no secret echo."""
import json,uuid
from pathlib import Path
from execution_logs import run_logged

def smoke(project,engine,runtime,environment):
 root=Path(project)/'.runtime';root.mkdir(mode=0o700,exist_ok=True)
 folder=root/('smoke-'+uuid.uuid4().hex);folder.mkdir(mode=0o700);cache=folder/'cache';cache.mkdir(mode=0o700);result=folder/'result.json'
 if engine=='python':
  script=folder/'check.py';script.write_text('import json,pathlib,tempfile,sys\np=pathlib.Path(sys.argv[1]);cache=pathlib.Path(sys.argv[2]);(cache/"probe").write_text("ok");(cache/"probe").unlink()\nwith tempfile.TemporaryFile() as f:f.write(b"ok");f.flush()\np.write_text(json.dumps({"tempfile_writable":True,"cache_writable":True}))\n');cmd=[runtime,str(script),str(result),str(cache)]
 else:
  script=folder/'check.R';script.write_text('args<-commandArgs(trailingOnly=TRUE)\np<-tempfile();writeLines("ok",p);stopifnot(file.exists(p));unlink(p)\nq<-file.path(args[2],"probe");writeLines("ok",q);unlink(q)\nwriteLines(\'{"tempfile_writable":true,"cache_writable":true}\',args[1])\n');cmd=[runtime,'--vanilla',str(script),str(result),str(cache)]
 try:
  process=run_logged(cmd,cwd=folder,env=dict(environment),timeout=15,log_dir=folder/'logs')
  if process.returncode:return {'status':'failed','exit_code':process.returncode,'private_logs':str(folder/'logs')}
  evidence=json.loads(result.read_text())
  if evidence!={'tempfile_writable':True,'cache_writable':True}:raise ValueError('invalid smoke evidence')
  return {'status':'passed',**evidence,'private_logs':str(folder/'logs')}
 except Exception as e:return {'status':'failed','error_type':type(e).__name__,'private_logs':str(folder/'logs')}
