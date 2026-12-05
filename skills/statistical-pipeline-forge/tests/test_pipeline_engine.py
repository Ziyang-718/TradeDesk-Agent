import copy,hashlib,json,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import pipeline_engine as pe
class Pipelines(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)/'experiment with spaces';self.root.mkdir();(self.root/'src').mkdir();(self.root/'data').mkdir();(self.root/'data/x.csv').write_text('x\n1\n2\n');(self.root/'src/one.py').write_text("import os,pathlib,json\np=pathlib.Path(os.environ['SF_RUN_DIR'])\n(p/'one.json').write_text(json.dumps({'answer':3}))\n");(self.root/'src/two.py').write_text("import os,pathlib,json\ni=json.loads(pathlib.Path(os.environ['SF_INPUTS']).read_text())\nv=json.loads(pathlib.Path(i['upstream']).read_text())\n(pathlib.Path(os.environ['SF_RUN_DIR'])/'two.csv').write_text('value\\n'+str(v['answer'])+'\\n')\n")
  self.spec={'schema_version':1,'id':'study','sources':{'raw':{'path':'data/x.csv','sha256':pe.fingerprint(self.root/'data/x.csv')}},'stages':[{'id':'one','engine':'python','entrypoint':'src/one.py','products':{'first':{'path':'one.json','contract':{'type':'json-v1','required_keys':['answer']}}}},{'id':'two','needs':['one'],'engine':'python','entrypoint':'src/two.py','inputs':{'upstream':{'stage':'one','product':'first'}},'products':{'second':{'path':'two.csv','contract':{'type':'table-v1','required_columns':['value'],'min_rows':1}}}}]};self.args=SimpleNamespace(python=sys.executable,rscript=str(self.root/'missing-R'))
 def tearDown(self):self.temp.cleanup()
 def run_spec(self):return pe.execute(self.root,self.spec,self.args,{},'example')
 def test_cli_descriptive_example(self):
  script=Path(__file__).resolve().parents[1]/'scripts/statforge.py';workspace=self.root/'new studies'
  def cli(*args):
   r=subprocess.run([sys.executable,str(script),*args,'--workspace',str(workspace)],capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stdout+r.stderr);return json.loads(r.stdout)
  cli('init','--id','case','--pipeline-example');planned=cli('plan','--id','case');self.assertEqual(planned['order'],['profile','summarize','render']);result=cli('run-pipeline','--id','case');out=Path(result['path']);m=json.loads((out/'manifest.json').read_text());self.assertEqual(m['status'],'succeeded');self.assertFalse((out/'residuals.csv').exists());self.assertTrue((out/'stages/render/out/summary.html').exists());self.assertEqual(m['report_status'],'succeeded')
 def test_structured_parser_budget(self):
  import pipeline_contracts as pc
  from unittest.mock import patch
  p=self.root/'big.json';p.write_text('{"payload":"1234567890"}')
  with patch.object(pc,'MAX_STRUCTURED_BYTES',8):
   with self.assertRaises(ValueError):pc.validate_product(self.root,'big.json',{'type':'json-v1'})
 def test_timeout_blocks_descendant(self):
  (self.root/'src/one.py').write_text('import time;time.sleep(1)');self.args.timeout=.01
  r=self.run_spec();m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(m['stages']['one']['error_type'],'TimeoutExpired');self.assertEqual(m['stages']['two']['status'],'blocked')
 def test_pure_plan_and_order(self):
  spec=copy.deepcopy(self.spec);spec['stages'].reverse();p=pe.plan(spec);self.assertEqual(p['order'],['one','two']);self.assertFalse((self.root/'runs').exists())
 def test_cycle_unknown_dependency_and_output_type_rejected(self):
  for mutate in [lambda s:s['stages'][0].update(needs=['two']),lambda s:s['stages'][0].update(needs=['unknown']),lambda s:s['stages'][0]['products']['first'].update(contract={'type':'guess'})]:
   spec=copy.deepcopy(self.spec);mutate(spec)
   with self.assertRaises(ValueError):pe.plan(spec)
 def test_two_contracts_then_relocate(self):
  a=self.run_spec();self.assertEqual(a['status'],'succeeded');m=json.loads((Path(a['path'])/'manifest.json').read_text());self.assertEqual(m['stages']['two']['status'],'succeeded');old=m['stages']['two']['products']['second']['sha256'];new=self.root.with_name('moved project');self.root.rename(new);self.root=new;b=self.run_spec();m=json.loads((Path(b['path'])/'manifest.json').read_text());self.assertEqual(old,m['stages']['two']['products']['second']['sha256'])
 def test_failure_blocks_descendant(self):
  (self.root/'src/one.py').write_text('raise RuntimeError("private detail")');r=self.run_spec();m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(r['status'],'failed');self.assertEqual(m['stages']['two']['status'],'blocked');self.assertNotIn('private detail',json.dumps(m))
 def test_missing_R_blocks_without_python_substitution(self):
  self.spec['stages'][0].update(engine='r',entrypoint='src/one.R');(self.root/'src/one.R').write_text('stop("must not run")');r=self.run_spec();self.assertEqual(r['status'],'blocked')
 def test_changed_source_rejected_before_run(self):
  (self.root/'data/x.csv').write_text('x\n99\n')
  with self.assertRaises(ValueError):self.run_spec()
  self.assertFalse((self.root/'runs').exists())
 def test_undeclared_output_fails(self):
  with (self.root/'src/one.py').open('a') as f:f.write("(p/'extra.txt').write_text('untracked')\n")
  self.assertEqual(self.run_spec()['status'],'failed')
 def test_input_reference_requires_dependency(self):
  self.spec['stages'][1]['needs']=[]
  with self.assertRaises(ValueError):pe.plan(self.spec)
 def test_reserved_environment_no_implicit_global_mutation(self):
  import os
  before=dict(os.environ);self.run_spec();self.assertEqual(before,dict(os.environ))
if __name__=='__main__':unittest.main()
