import copy,csv,json,os,stat,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import statforge as sf
import pipeline_engine as pe
from run_evidence import verify_run
from execution_logs import MAX_LOG_BYTES

class PredictionWorkflow(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.w=Path(self.tmp.name)/'work space';self.initialized=sf.init(self.w,'predict','python',prediction_example=True);self.p,self.c=sf.resolve(self.w,'predict');self.args=SimpleNamespace(python=sys.executable,rscript=None,timeout=15);self.spec=json.loads((self.p/'config/pipeline.json').read_text())
 def tearDown(self):self.tmp.cleanup()
 def execute(self):return pe.execute(self.p,self.spec,self.args,sf.env_for(self.p,self.c),'predict')
 def revise_csv(self,source,mutate):
  path=self.p/self.spec['sources'][source]['path']
  with path.open() as f:r=list(csv.DictReader(f))
  mutate(r)
  with path.open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(r[0]));w.writeheader();w.writerows(r)
  self.spec['sources'][source]['sha256']=pe.fingerprint(path)
 def test_real_entrypoint_and_legacy_status(self):
  self.assertEqual(self.initialized['mode'],'research')
  r=self.execute();m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(m['scientific_status'],'protocol_checks_passed');self.assertEqual(verify_run(r['path'])['status'],'verified')
  spec=copy.deepcopy(self.spec);spec.pop('study');r=pe.execute(self.p,spec,self.args,{},'predict');m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertEqual(m['scientific_status'],'not_evaluated')
 def test_final_label_perturbation_does_not_change_fit_or_selection(self):
  first=self.execute();a=Path(first['path']);self.revise_csv('test-labels',lambda r:[x.update(y=str(float(x['y'])+1000)) for x in r]);second=self.execute();b=Path(second['path'])
  for path in ['stages/fit/out/candidates.json','stages/select/out/selected.json']:self.assertEqual((a/path).read_bytes(),(b/path).read_bytes())
  first_metrics=json.loads((a/'stages/evaluate/out/metrics.json').read_text());second_metrics=json.loads((b/'stages/evaluate/out/metrics.json').read_text());self.assertEqual(first_metrics['rmse'],0);self.assertAlmostEqual(second_metrics['rmse'],1000)
  fit_inputs=json.loads((b/'stages/fit/inputs.json').read_text());self.assertEqual(set(fit_inputs),{'train'});self.assertNotIn('test-labels',json.dumps(fit_inputs))
 def test_late_release_fails_before_any_fit_executes(self):
  self.revise_csv('availability',lambda r:r[-1].update(available_at='2030-01-01T00:00:00Z'));r=self.execute();out=Path(r['path']);m=json.loads((out/'manifest.json').read_text());self.assertEqual(r['status'],'failed');self.assertEqual(m['scientific_status'],'protocol_checks_failed');self.assertFalse((out/'stages/fit').exists())
 def test_final_labels_cannot_be_delivered_to_fit(self):
  self.spec['stages'][0]['inputs']['oops']={'source':'test-labels'}
  with self.assertRaisesRegex(ValueError,'fit/select'):pe.plan(self.spec)
 def test_test_metrics_cannot_feed_selection_through_report(self):
  s=self.spec['stages'];s[0]['inputs']['leak']={'stage':'render','product':'report'};s[0]['needs']=['render']
  # This is a dependency cycle first; a second branch tests direct taint downgrade.
  with self.assertRaises(ValueError):pe.plan(self.spec)
  self.spec['stages'][0]['needs']=[];self.spec['stages'][0]['inputs'].pop('leak');self.spec['stages'][2]['products']['metrics']['access']='development'
  with self.assertRaisesRegex(ValueError,'evaluation outputs'):pe.plan(self.spec)
 def test_final_label_taint_cannot_be_laundered_by_prepare(self):
  self.spec['stages'][0].update(role='prepare',inputs={'raw':{'source':'test-labels'}})
  with self.assertRaises(ValueError):pe.plan(self.spec)
 def test_failed_process_keeps_private_trace_and_cannot_be_marked_verified(self):
  (self.p/'src/stages/fit.py').write_text('import sys\nprint("private-demo-token",file=sys.stderr)\nraise RuntimeError("local traceback detail")\n')
  r=self.execute();out=Path(r['path']);m=json.loads((out/'manifest.json').read_text());self.assertEqual(r['status'],'failed');log=out/'stages/fit/logs/stderr.log';self.assertIn('local traceback detail',log.read_text());self.assertEqual(stat.S_IMODE(log.stat().st_mode),0o600);self.assertNotIn('private-demo-token',json.dumps(m));self.assertNotIn('private-demo-token',(out/'report.html').read_text())
  m.update(status='succeeded',report_status='succeeded');m['stages']['fit']['status']='succeeded';(out/'manifest.json').write_text(json.dumps(m))
  with self.assertRaisesRegex(ValueError,'receipt'):verify_run(out)
 def test_bounded_logs_do_not_deadlock_or_silently_drop_status(self):
  path=self.p/'src/stages/fit.py';path.write_text('print("X"*'+str(MAX_LOG_BYTES+50000)+')\n'+path.read_text());r=self.execute();out=Path(r['path']);self.assertEqual(r['status'],'succeeded');receipt=json.loads((out/'stages/fit/logs/receipt.json').read_text());meta=receipt['logs']['stdout'];self.assertTrue(meta['truncated']);self.assertEqual(meta['bytes_saved'],MAX_LOG_BYTES);self.assertGreater(meta['bytes_seen'],meta['bytes_saved']);self.assertEqual(verify_run(out)['status'],'verified')
 def test_placeholder_study_blocks_preflight(self):
  path=self.p/'config/study.json';p=json.loads(path.read_text());p['question']='REPLACE';path.write_text(json.dumps(p))
  with self.assertRaises(ValueError):self.execute()
  self.assertEqual(list((self.p/'runs').iterdir()),[])
 def test_fresh_run_rechecks_edited_final_artifact(self):
  r=self.execute();out=Path(r['path']);path=out/'stages/evaluate/out/metrics.json';path.chmod(0o644);path.write_text('{}')
  with self.assertRaises(ValueError):verify_run(out)
 def test_evaluation_cannot_run_before_model_selection(self):
  self.spec['stages'][2]['needs']=[];self.spec['stages'][2]['inputs'].pop('selected')
  with self.assertRaisesRegex(ValueError,'final evaluation'):pe.plan(self.spec)
 def test_conflicting_source_alias_cannot_relabel_final_file(self):
  self.spec['sources']['alias']=dict(self.spec['sources']['test-labels'],access='development')
  with self.assertRaisesRegex(ValueError,'conflicting access'):pe.plan(self.spec)
 def test_orchestrator_snapshot_changes_are_detected(self):
  r=self.execute();out=Path(r['path']);(out/'runner/study_guard.py').write_text('# changed audit code')
  with self.assertRaisesRegex(ValueError,'orchestrator'):verify_run(out)
 def test_time_audit_and_flow_are_both_required(self):
  # Removing the ledger is not an opt-out for an as-of study.
  self.spec['study'].pop('availability');r=self.execute();self.assertEqual(r['status'],'failed')

if __name__=='__main__':unittest.main()
