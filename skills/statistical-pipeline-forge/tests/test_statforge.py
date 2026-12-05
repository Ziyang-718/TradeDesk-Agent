import importlib.util, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
SCRIPT=Path(__file__).resolve().parents[1]/'scripts/statforge.py'
spec=importlib.util.spec_from_file_location('sf',SCRIPT);sf=importlib.util.module_from_spec(spec);spec.loader.exec_module(sf)
class Workflows(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.w=Path(self.t.name)/'studies with spaces'
 def tearDown(self):self.t.cleanup()
 def cli(self,*args,code=0):
  p=subprocess.run([sys.executable,str(SCRIPT),*args,'--workspace',str(self.w)],capture_output=True,text=True)
  self.assertEqual(p.returncode,code,p.stdout+p.stderr);return json.loads(p.stdout)
 def init(self,i='alpha',engine='python'):
  self.cli('init','--id',i,'--engine',engine);return self.w/'experiments'/i
 def test_independent_env_and_no_host_secret(self):
  a=self.init();b=self.init('beta')
  (a/'.env').write_text('TOKEN=alpha\n');(b/'.env').write_text('TOKEN=beta\n')
  old=os.environ.get('HOST_PRIVATE_TOKEN');os.environ['HOST_PRIVATE_TOKEN']='private'
  try:
   ea=sf.env_for(a,{'inherited_env':[]});eb=sf.env_for(b,{'inherited_env':[]})
   self.assertEqual(ea['TOKEN'],'alpha');self.assertEqual(eb['TOKEN'],'beta');self.assertNotIn('HOST_PRIVATE_TOKEN',ea);self.assertNotIn('TOKEN',os.environ)
  finally:
   if old is None:os.environ.pop('HOST_PRIVATE_TOKEN',None)
   else:os.environ['HOST_PRIVATE_TOKEN']=old
 def test_run_move_and_immutable_ids(self):
  self.init();r1=self.cli('run','--id','alpha');self.w.rename(self.w.with_name('moved'));self.w=self.w.with_name('moved')
  r2=self.cli('run','--id','alpha');self.assertNotEqual(r1['run_id'],r2['run_id'])
  p=self.w/'experiments/alpha/runs'/r2['run_id'];m=json.loads((p/'manifest.json').read_text())
  self.assertEqual(m['status'],'succeeded');self.assertLess(m['metrics']['rmse'],.3);self.assertEqual(len(m['artifacts']),4)
  self.assertEqual(self.cli('dashboard')['runs'],2)
 def test_data_mutation_refused(self):
  p=self.init();(p/'data/raw/demo.csv').write_text('x,y\n1,2\n');self.cli('run','--id','alpha',code=2)
  self.assertEqual(list((p/'runs').iterdir()),[])
 def test_failure_retained_without_secret(self):
  p=self.init();(p/'src/pipeline.py').write_text('import os\nprint(os.environ["TOKEN"])\nraise ValueError(os.environ["TOKEN"])\n');(p/'.env').write_text('TOKEN=DO_NOT_LEAK\n')
  r=self.cli('run','--id','alpha',code=2);m=(Path(r['path'])/'manifest.json').read_text()
  self.assertIn('failed',m);self.assertNotIn('DO_NOT_LEAK',m)
 def test_timeout_retained(self):
  p=self.init();(p/'src/pipeline.py').write_text('import time\ntime.sleep(10)\n');r=self.cli('run','--id','alpha','--timeout','.05',code=2)
  self.assertEqual(json.loads((Path(r['path'])/'manifest.json').read_text())['error_type'],'TimeoutExpired')
 def test_malformed_outputs_fail(self):
  p=self.init();(p/'src/pipeline.py').write_text('import os,pathlib\n(pathlib.Path(os.environ["SF_RUN_DIR"])/"metrics.json").write_text("{}")\n')
  self.assertEqual(self.cli('run','--id','alpha',code=2)['status'],'failed')
 def test_duplicate_and_traversal_refused(self):
  self.init();self.cli('init','--id','alpha',code=2);self.cli('init','--id','../escape',code=2)
  r=json.loads((self.w/'registry.json').read_text());r['experiments']['alpha']='../outside';(self.w/'registry.json').write_text(json.dumps(r));self.cli('doctor','--id','alpha',code=2)
 def test_literal_env(self):
  p=self.init();(p/'.env').write_text('TOKEN=$(echo secret)\n');self.assertEqual(sf.env_for(p,{})['TOKEN'],'$(echo secret)')
  (p/'.env').write_text('PYTHONPATH=/bad\n');self.cli('run','--id','alpha',code=2)
 def test_r_missing_is_blocked(self):
  self.init(engine='r');r=self.cli('run','--id','alpha','--rscript',str(self.w/'missing-Rscript'),code=2);self.assertEqual(r['status'],'blocked')
 def test_registry_lock_refuses_write(self):
  self.init();(self.w/'.registry.lock').write_text('');self.cli('init','--id','beta',code=2);self.assertFalse((self.w/'experiments/beta').exists())
 @unittest.skipUnless(shutil.which('Rscript'),'Rscript is unavailable')
 def test_r_python_parity(self):
  self.init();self.init('beta','r');a=self.cli('run','--id','alpha');b=self.cli('run','--id','beta')
  am=json.loads((Path(a['path'])/'metrics.json').read_text());bm=json.loads((Path(b['path'])/'metrics.json').read_text());self.assertAlmostEqual(am['rmse'],bm['rmse'],places=9)
if __name__=='__main__':unittest.main()
