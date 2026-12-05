"""Regressions from a real user's legacy-run experience."""
import csv,json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import statforge as sf
import data_quality as dq
class Feedback(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.w=Path(self.t.name)/'w';sf.init(self.w,'case','python');self.p,self.c=sf.resolve(self.w,'case');self.a=SimpleNamespace(python=sys.executable,rscript=None,timeout=10)
 def tearDown(self):self.t.cleanup()
 def run_case(self):return sf.run(self.p,self.c,self.a)
 def append(self,text):
  path=self.p/'src/pipeline.py';path.write_text(path.read_text()+'\n'+text+'\n')
 def bind(self,**kwargs):sf.bind(self.p,self.c,SimpleNamespace(data='data/raw/demo.csv',entrypoint='src/pipeline.py',**kwargs))
 def test_placeholder_plan_loud_in_manifest_and_report(self):
  r=self.run_case();out=Path(r['path']);m=json.loads((out/'manifest.json').read_text());self.assertFalse(m['plan_declared']);self.assertGreater(len(m['plan_audit']['missing_fields']),0);self.assertIn('估计目标',(out/'report.html').read_text());self.assertIn('未声明',(out/'report.html').read_text())
 def test_nonzero_with_valid_outputs_stays_failed_but_has_separate_artifact_status(self):
  self.append('raise SystemExit(1)');r=self.run_case();m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(r['status'],'failed');self.assertEqual(m['failure_category'],'subprocess_failed');self.assertEqual(m['artifact_diagnostic']['status'],'valid_but_not_accepted');self.assertEqual(m['exit_code'],1)
 def test_numeric_discrepancy_is_aggregate_and_actionable(self):
  self.append("q=p/'metrics.json';m=json.loads(q.read_text());m['rmse']+=.001;q.write_text(json.dumps(m))");self.bind();r=self.run_case();m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(m['failure_category'],'contract_violated');self.assertAlmostEqual(m['numeric_discrepancy']['absolute_difference'],.001)
 def test_auxiliary_source_is_snapshotted_and_changed_source_is_refused(self):
  f=self.p/'data/raw/geo.csv';f.write_text('lat,lon\n1,2\n');self.bind(aux=['data/raw/geo.csv']);r=self.run_case();m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(len(m['auxiliary_sources']),1);f.write_text('lat,lon\n3,4\n')
  with self.assertRaises(ValueError):self.run_case()
 def test_doctor_routes_and_smokes_current_environment(self):
  self.a.smoke=True;r=sf.doctor(self.p,self.c,self.a);self.assertIn('recommended_workflow',r);self.assertEqual(r['smoke']['status'],'passed');self.assertFalse(r['plan_declared'])
 def test_stream_profile_reads_beyond_old_limit(self):
  f=self.p/'data/raw/big.csv'
  with f.open('w') as s:s.write('x,g\n');s.writelines(f'{i},a\n' for i in range(100005))
  r=dq.profile_stream(f,numeric_columns=['x']);self.assertEqual(r['n_rows'],100005);self.assertAlmostEqual(r['columns']['x']['mean'],50002);self.assertFalse(r['changes_applied'])
 def test_demo_cannot_report_forged_rmse_either(self):
  self.append("q=p/'metrics.json';m=json.loads(q.read_text());m['rmse']=999;q.write_text(json.dumps(m))")
  r=self.run_case();self.assertEqual(r['status'],'failed');m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(m['numeric_discrepancy']['reported'],999)
 def test_init_generates_executable_contract_tests(self):
  import subprocess
  script=self.p/'tests/test_safety_contracts.py';self.assertTrue(script.exists());r=subprocess.run([sys.executable,'-m','unittest','discover','-s',str(self.p/'tests')],capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertIn('Ran 4 tests',r.stderr)
if __name__=='__main__':unittest.main()
