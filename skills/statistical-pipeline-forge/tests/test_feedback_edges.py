import copy,csv,json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import statforge as sf
import data_quality as dq
from replay_run import replay
from analysis_context import inspect_plan,split_ranges
from auxiliary_sources import register
class Edges(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.w=Path(self.t.name)/'w';sf.init(self.w,'case','python');self.p,self.c=sf.resolve(self.w,'case');self.a=SimpleNamespace(python=sys.executable,rscript=None,timeout=10,smoke=False,run_id=None)
 def tearDown(self):self.t.cleanup()
 def table(self,name,head,rows):
  p=self.p/name;p.parent.mkdir(parents=True,exist_ok=True)
  with p.open('w',newline='') as f:w=csv.writer(f);w.writerow(head);w.writerows(rows)
  return p
 def times(self):
  raw=self.table('data/raw/time.csv',['id','x','y','date','origin'],[['A',1,0,'2020-01-01','2019-12-31'],['A',3,0,'2020-01-02','2020-01-01'],['A',999,0,'2020-01-03','2020-01-02']]);split=self.table('data/raw/split.csv',['row','split'],[[0,'train'],[1,'train'],[2,'test']]);return raw,split
 def test_entity_only_date_overlap_is_visible_not_automatically_rejected(self):
  raw,split=self.times();rows=[['A',1,0,'2020-01-01'],['A',3,0,'2020-01-02'],['B',999,0,'2020-01-01']];raw=self.table('data/raw/time.csv',['id','x','y','date'],rows)
  s=dq.fit_preprocess(raw,split,['x'],'y','id','entity','date');self.assertTrue(s['time_audit']['range_overlap_with_train']['test']);self.assertFalse(s['time_audit']['temporal_separation_enforced'])
 def test_time_axis_allows_repeated_entity_but_rejects_late_train(self):
  raw,split=self.times();s=dq.fit_preprocess(raw,split,['x'],'y','id','time','date');self.assertFalse(s['entity_separation_enforced']);self.assertTrue(s['time_audit']['time_overlap_checked'])
  with self.assertRaises(ValueError):dq.fit_preprocess(raw,split,['x'],'y','id','time','date','origin')
 def test_both_axis_enforces_entity_and_time(self):
  raw,split=self.times()
  with self.assertRaises(ValueError):dq.fit_preprocess(raw,split,['x'],'y','id','both','date')
 def test_stream_no_silent_prefix_and_no_fake_exact_cardinality(self):
  p=self.table('data/raw/x.csv',['x'],[[1],[2],[3]])
  with self.assertRaises(ValueError):dq.profile_stream(p,max_rows=2)
  x=dq.profile_stream(p,numeric_columns=['x'],distinct_limit=1);self.assertFalse(x['columns']['x']['unique_exact']);self.assertEqual(x['columns']['x']['unique_nonmissing_lower_bound'],1)
 def test_stream_numeric_missing_and_invalid_are_distinct(self):
  p=self.table('data/raw/x.csv',['x'],[[''],['NA'],[1],[3]])
  x=dq.profile_stream(p,numeric_columns=['x']);self.assertEqual(x['columns']['x']['missing'],1);self.assertEqual(x['columns']['x']['numeric_parse_failures'],1);self.assertEqual(x['columns']['x']['mean'],2)
 def test_stream_changed_source_refused(self):
  p=self.table('data/raw/x.csv',['x'],[[1],[2]])
  with patch('streaming_profile.digest',side_effect=['a','b']):
   with self.assertRaisesRegex(ValueError,'changed'):dq.profile_stream(p)
 def test_large_bind_requires_explicit_streaming_not_granularity_change(self):
  p=self.p/'data/raw/large.csv'
  with p.open('w') as f:f.write('x,y\n');f.writelines('1,2\n' for _ in range(100001))
  a=SimpleNamespace(data='data/raw/large.csv',entrypoint='src/pipeline.py',streaming=False)
  with self.assertRaises(ValueError):sf.bind(self.p,self.c,a)
  a.streaming=True;self.assertEqual(sf.bind(self.p,self.c,a)['status'],'bound')
 def test_aux_metadata_redacts_uri_secrets_and_pins_bytes(self):
  self.table('data/raw/geo.csv',['lat'],[[1]]);metadata=self.p/'config/aux.json';metadata.write_text(json.dumps({'sources':[{'path':'data/raw/geo.csv','uri':'https://name:password@example.org/geo?token=hidden','license':'CC0','version':'v1'}]}));r=register(self.p,['data/raw/geo.csv'],'config/aux.json');self.assertEqual(r[0]['uri'],'https://example.org/geo');self.assertNotIn('hidden',json.dumps(r));self.assertEqual(len(r[0]['sha256']),64)
 def test_replay_uses_frozen_input_and_code_not_current_files(self):
  first=sf.run(self.p,self.c,self.a);original=Path(first['path']);before=(original/'manifest.json').read_bytes();(self.p/'src/pipeline.py').write_text('raise RuntimeError("current modified code must not run")');(self.p/'data/raw/demo.csv').write_text('changed')
  self.a.run_id=first['run_id'];r=replay(self.p,self.c,self.a);self.assertEqual(r['status'],'succeeded');self.assertFalse(r['replay']['environment_recreated']);self.assertEqual(before,(original/'manifest.json').read_bytes());self.assertEqual(sf.dashboard(self.w)['runs'],2)
 def test_replay_mutated_archive_refused(self):
  first=sf.run(self.p,self.c,self.a);out=Path(first['path']);(out/'pipeline.py').write_text('different');self.a.run_id=first['run_id']
  with self.assertRaises(ValueError):replay(self.p,self.c,self.a)
 def test_dag_replay_and_evidence(self):
  import pipeline_engine as pe
  from run_evidence import verify_run
  other=self.w/'experiments'/'pred';sf.init(self.w,'pred','python',prediction_example=True);p,c=sf.resolve(self.w,'pred');spec=json.loads((p/'config/pipeline.json').read_text());r=pe.execute(p,spec,self.a,sf.env_for(p,c),'pred');self.a.run_id=r['run_id'];result=replay(p,c,self.a);self.assertEqual(result['status'],'succeeded');self.assertEqual(verify_run(result['path'])['status'],'verified')
 def test_bound_split_summary_is_pinned_and_shown(self):
  raw,split=self.times();a=SimpleNamespace(data='data/raw/time.csv',entrypoint='src/pipeline.py',splits='data/raw/split.csv',split_axis='time',time_column='date',as_of_column=None,entity='id');sf.bind(self.p,self.c,a)
  # This adapter deliberately fails on schema; the snapshot should still expose the split metadata.
  r=sf.run(self.p,self.c,self.a);m=json.loads((Path(r['path'])/'manifest.json').read_text());self.assertTrue(m['split_summary']['time_overlap_checked']);self.assertIn('split-assignment.csv',m['metadata_sha256']);self.assertIn('2020-01-03',json.dumps(m['split_summary']))
 def test_dashboard_marks_manual_source(self):
  r=sf.run(self.p,self.c,self.a);f=Path(r['path'])/'manifest.json';m=json.loads(f.read_text());m['status_source']='manual_override';f.write_text(json.dumps(m));sf.dashboard(self.w);s=(self.w/'dashboard.html').read_text();self.assertIn('manual_override',s);self.assertIn('background:',s)
if __name__=='__main__':unittest.main()
