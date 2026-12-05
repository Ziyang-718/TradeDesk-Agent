"""Scientific failure cases; never substitute artifact existence for semantics."""
import copy,csv,importlib,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))

def protocol():
 return {'schema_version':1,'task':'forecast','question':'Predict next-day reported cases','target':{'name':'cases','unit':'people/day','horizon_seconds':86400},'observation_unit':'county-day','split':{'scheme':'space_time','entity_column':'county','time_column':'date'},'availability_policy':'as_of','vintage_policy':'as_released','features':[{'name':'lag_cases','kind':'observed','lag_seconds':86400,'future_window_seconds':0,'uses_labels':True}], 'primary_metrics':[{'name':'rmse','unit':'people/day'}],'baseline':'last available daily count','assumptions':['reported counts can be revised'],'scope':'Future county outcomes only under stated reporting availability','fold_cutoffs':{'f1':'2020-02-01T00:00:00Z'}}

class Guard(unittest.TestCase):
 def setUp(self):
  self.g=importlib.import_module('study_guard');self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
  self.p=protocol();self.obs=[{'prediction_id':'a','entity_id':'A','split':'train','fold':'f1','prediction_at':'2020-01-30T00:00:00Z','target_start':'2020-01-30T00:00:00Z','target_end':'2020-01-31T00:00:00Z','label_available_at':'2020-01-31T12:00:00Z'},{'prediction_id':'b','entity_id':'B','split':'test','fold':'f1','prediction_at':'2020-02-01T00:00:00Z','target_start':'2020-02-01T00:00:00Z','target_end':'2020-02-02T00:00:00Z','label_available_at':'2020-02-03T00:00:00Z'}]
  self.av=[{'prediction_id':'a','feature':'lag_cases','feature_time':'2020-01-29T00:00:00Z','available_at':'2020-01-29T00:00:00Z','vintage_at':'2020-01-29T00:00:00Z','label_source_split':'train'},{'prediction_id':'b','feature':'lag_cases','feature_time':'2020-01-31T00:00:00Z','available_at':'2020-01-31T00:00:00Z','vintage_at':'2020-01-31T00:00:00Z','label_source_split':'train'}]
 def tearDown(self):self.tmp.cleanup()
 def audit(self):
  for name,rows in [('observations',self.obs),('availability',self.av)]:
   with (self.root/(name+'.csv')).open('w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
  return self.g.audit(self.p,self.root/'observations.csv',self.root/'availability.csv')
 def test_valid_asof_and_no_final_values_needed(self):
  r=self.audit();self.assertEqual(r['status'],'passed');self.assertEqual(r['observations'],2)
 def test_late_release_is_not_saved_by_old_event_date(self):
  self.av[-1]['available_at']='2020-02-02T00:00:00Z'
  with self.assertRaisesRegex(ValueError,'available'):self.audit()
 def test_later_revision_rejected(self):
  self.av[-1]['vintage_at']='2021-01-01T00:00:00Z'
  with self.assertRaisesRegex(ValueError,'vintage'):self.audit()
 def test_unavailable_training_label_rejected(self):
  self.obs[0]['label_available_at']='2020-02-02T00:00:00Z'
  with self.assertRaisesRegex(ValueError,'training label'):self.audit()
 def test_group_overlap_within_fold_rejected(self):
  self.obs[-1]['entity_id']='A'
  with self.assertRaisesRegex(ValueError,'entity'):self.audit()
 def test_missing_feature_and_test_label_feature_rejected(self):
  self.av.pop()
  with self.assertRaisesRegex(ValueError,'coverage'):self.audit()
 def test_final_label_as_feature_rejected(self):
  self.av[-1]['label_source_split']='test'
  with self.assertRaisesRegex(ValueError,'label source'):self.audit()
 def test_placeholder_and_unknown_fields_refused(self):
  for mutate in [lambda p:p.update(question='REPLACE'),lambda p:p.update(availabilty_policy='as_of')]:
   p=copy.deepcopy(self.p);mutate(p)
   with self.assertRaises(ValueError):self.g.validate_protocol(p)
 def test_centered_window_negative_lag_and_latest_snapshot_refused(self):
  for mutate in [lambda p:p['features'][0].update(lag_seconds=-1),lambda p:p['features'][0].update(future_window_seconds=1),lambda p:p.update(vintage_policy='latest_revised')]:
   p=copy.deepcopy(self.p);mutate(p)
   with self.assertRaises(ValueError):self.g.validate_protocol(p)
 def test_known_ahead_covariate_allowed(self):
  self.p['features'][0].update(kind='known_ahead',lag_seconds=-86400,future_window_seconds=86400,uses_labels=False)
  for a in self.av:a['label_source_split']='none';a['feature_time']='2020-03-01T00:00:00Z'
  self.assertEqual(self.audit()['status'],'passed')
 def test_forecast_rejects_group_only_split(self):
  self.p['split']['scheme']='group'
  with self.assertRaises(ValueError):self.g.validate_protocol(self.p)
 def test_naive_timezone_and_bool_horizon_rejected(self):
  self.p['target']['horizon_seconds']=True
  with self.assertRaises(ValueError):self.g.validate_protocol(self.p)
 def test_event_time_cannot_hide_behind_early_release(self):
  self.av[-1]['feature_time']='2020-02-02T00:00:00Z'
  with self.assertRaisesRegex(ValueError,'feature time'):self.audit()
 def test_validation_labels_must_arrive_before_final_origin(self):
  v=dict(self.obs[-1],prediction_id='v',entity_id='V',split='validation')
  self.obs.append(v);self.av.append(dict(self.av[-1],prediction_id='v'))
  with self.assertRaisesRegex(ValueError,'validation label'):self.audit()
 def test_training_cannot_see_validation_future(self):
  v=dict(self.obs[0],prediction_id='v',entity_id='V',split='validation',prediction_at='2020-01-30T12:00:00Z')
  self.obs.append(v);self.av.append(dict(self.av[0],prediction_id='v'))
  with self.assertRaisesRegex(ValueError,'validation prediction'):self.audit()
 def test_spatial_blocks_cannot_cross_sets(self):
  self.p.update(task='spatial_interpolation',availability_policy='retrospective',vintage_policy='latest_revised')
  self.p['split']['scheme']='spatial_block'
  for r in self.obs:r['block_id']='same-block'
  with self.assertRaisesRegex(ValueError,'spatial block'):self.audit()
 def test_forecast_horizon_mismatch_rejected(self):
  self.obs[-1]['target_end']='2020-02-02T01:00:00Z'
  with self.assertRaisesRegex(ValueError,'horizon'):self.audit()
 def test_timestamps_without_timezone_rejected(self):
  self.av[-1]['available_at']='2020-01-31T00:00:00'
  with self.assertRaisesRegex(ValueError,'timezone'):self.audit()
 def test_duplicate_prediction_id_rejected(self):
  self.obs[-1]['prediction_id']='a'
  with self.assertRaisesRegex(ValueError,'duplicate prediction'):self.audit()
 def test_nowcast_checks_training_cutoff_and_not_future_target(self):
  self.p.update(task='nowcast');self.p['target']['horizon_seconds']=0
  from datetime import datetime,timedelta
  for r in self.obs:
   end=datetime.fromisoformat(r['prediction_at'].replace('Z','+00:00'));r.update(target_start=(end-timedelta(days=1)).isoformat(),target_end=end.isoformat())
  self.assertEqual(self.audit()['status'],'passed')
  self.obs[0]['label_available_at']='2020-02-03T00:00:00Z'
  with self.assertRaisesRegex(ValueError,'training label'):self.audit()
 def test_row_budget_fails_without_prefix_success(self):
  from unittest.mock import patch
  with patch.object(self.g,'MAX_ROWS',1):
   with self.assertRaisesRegex(ValueError,'budget'):self.audit()
 def test_missing_spatial_block_is_not_implicitly_random(self):
  self.p.update(task='spatial_interpolation',availability_policy='retrospective',vintage_policy='unknown')
  self.p['split']['scheme']='spatial_block'
  with self.assertRaises(ValueError):self.audit()
 def test_random_input_order_does_not_change_audit(self):
  a=self.audit();self.obs.reverse();self.av.reverse();b=self.audit();self.assertEqual(a['observations'],b['observations']);self.assertEqual(a['status'],b['status'])

if __name__=='__main__':unittest.main()
