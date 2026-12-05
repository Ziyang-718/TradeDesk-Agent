import csv,json,subprocess,sys,tempfile,unittest
from pathlib import Path
SCRIPT=Path(__file__).resolve().parents[1]/'scripts/statforge.py'
class Research(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.w=Path(self.tmp.name)/'workspace with space';self.cli('init','--id','study');self.p=self.w/'experiments/study'
 def tearDown(self):self.tmp.cleanup()
 def cli(self,*args,code=0):
  r=subprocess.run([sys.executable,str(SCRIPT),*args,'--workspace',str(self.w)],capture_output=True,text=True);self.assertEqual(r.returncode,code,r.stdout+r.stderr);return json.loads(r.stdout)
 def bind(self):return self.cli('bind','--id','study','--data','data/raw/demo.csv','--entrypoint','src/pipeline.py')
 def test_same_runner_research_and_move(self):
  self.bind();r=self.cli('run','--id','study');m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(m['mode'],'research');self.assertIn('pipeline.py',m['source_tree_sha256']);self.assertFalse(m['production_ready']);self.w.rename(self.w.with_name('relocated'));self.w=self.w.with_name('relocated');self.cli('run','--id','study')
 def test_bind_retains_existing_source_license(self):
  f=self.p/'data-sources.json';m=json.loads(f.read_text());m['license']='synthetic fixture license';f.write_text(json.dumps(m));self.bind();self.assertEqual(json.loads(f.read_text())['license'],'synthetic fixture license')
 def test_bind_missing_and_path_escape_refused(self):self.cli('bind','--id','study','--data','../a.csv','--entrypoint','src/pipeline.py',code=2)
 def test_real_source_mutation_refused(self):
  self.bind();(self.p/'data/raw/demo.csv').write_text('x,y\n1,2\n');self.cli('run','--id','study',code=2)
 def test_rmse_independently_verified(self):
  p=self.p/'src/pipeline.py';p.write_text(p.read_text().replace("'rmse':math.sqrt(sum(r*r for y,pred,r in res)/len(res))","'rmse':999.0"));self.bind();r=self.cli('run','--id','study',code=2);self.assertEqual(r['status'],'failed')
if __name__=='__main__':unittest.main()
