import csv,importlib.util,json,subprocess,sys,tempfile,unittest
from pathlib import Path
SCRIPTS=Path(__file__).resolve().parents[1]/'scripts';sys.path.insert(0,str(SCRIPTS));import data_quality as dq
class Quality(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name)
 def tearDown(self):self.tmp.cleanup()
 def table(self,name,head,rows):
  p=self.p/name
  with p.open('w',newline='') as f:w=csv.writer(f);w.writerow(head);w.writerows(rows)
  return p
 def test_profile_no_change_no_raw_values_and_entity_overlap(self):
  p=self.table('raw.csv',['id','split','x'],[['private-person','train','1'],['private-person','test','NA'],['other','train','999']]);before=p.read_bytes();r=dq.profile(p,['NA'],'id','split');self.assertEqual(r['split_overlap']['entities_in_multiple_splits'],1);self.assertEqual(p.read_bytes(),before);self.assertNotIn('private-person',json.dumps(r));self.assertEqual(r['columns']['x']['missing'],1)
 def test_reject_ragged_and_duplicate_header(self):
  for text in ('x,x\n1,2\n','x,y\n1\n'):
   p=self.p/'bad.csv';p.write_text(text)
   with self.assertRaises(ValueError):dq.load(p)
 def test_missing_codes_are_explicit(self):
  p=self.table('x.csv',['country'],[['NA'],['']]);self.assertEqual(dq.profile(p)['columns']['country']['missing'],1)
 def test_bad_recipe_types_and_separator_rejected(self):
  for recipe in ({'steps':[{'op':'missing_codes','column':'x','values':'NA'}]},{'steps':[{'op':'number','column':'x','thousands':'oops','errors':'missing'}]},{'steps':[{'op':'date','column':'x'}]}):
   with self.assertRaises(ValueError):dq.validate_recipe(recipe)
 def test_clean_explicit_audited_no_drop(self):
  p=self.table('x.csv',['id','x'],[['a',' 1 '],['a','NA']]);recipe={'protected_columns':['id'],'steps':[{'op':'trim','column':'x','reason':'format'},{'op':'missing_codes','column':'x','values':['NA'],'reason':'dictionary'}]};h,r,l=dq.clean(p,recipe);self.assertEqual(len(r),2);self.assertEqual(l['rows_deleted'],0);self.assertEqual(l['steps'][0]['cells_changed'],1);self.assertEqual(r[1]['x'],'')
 def test_refuse_implicit_fill_and_protected_changes(self):
  p=self.table('x.csv',['target'],[['2']])
  for rec in ({'steps':[{'op':'impute','column':'target','reason':'x'}]},{'protected_columns':['target'],'steps':[{'op':'trim','column':'target','reason':'x'}]},{'steps':[{'op':'trim','column':'target'}]}):
   with self.assertRaises(ValueError):dq.clean(p,rec)
 def test_numeric_invalid_and_percent_not_silently_stripped(self):
  p=self.table('x.csv',['x'],[['12%']])
  with self.assertRaises(ValueError):dq.clean(p,{'steps':[{'op':'number','column':'x','reason':'cast'}]})
 def test_training_state_unchanged_by_heldout_values_and_labels(self):
  p=self.table('x.csv',['x','target'],[['1','0'],['3','1'],['','2'],['100','3']]);sp=self.table('split.csv',['row','split'],[[0,'train'],[1,'train'],[2,'test'],[3,'test']]);a=dq.fit_preprocess(p,sp,['x'],'target');self.assertEqual(a['parameters']['x']['median'],2)
  p=self.table('x.csv',['x','target'],[['1','999'],['3','999'],['','-999'],['10000000','-999']]);b=dq.fit_preprocess(p,sp,['x'],'target');self.assertEqual(a['parameters'],b['parameters']);self.assertEqual(a['training_rows_sha256'],b['training_rows_sha256']);_,rows=dq.transform(p,b);self.assertEqual(float(rows[2]['x']),0);self.assertEqual(rows[2]['target'],'-999')
 def test_target_cannot_be_feature_or_imputed(self):
  p=self.table('x.csv',['x','target'],[['1',''],['2','4']]);sp=self.table('s.csv',['row','split'],[[0,'train'],[1,'train']])
  with self.assertRaises(ValueError):dq.fit_preprocess(p,sp,['target'],'target')
 def test_entity_overlap_refused_when_declared(self):
  p=self.table('x.csv',['id','x','target'],[['a','1','2'],['b','2','4'],['a','3','6']]);sp=self.table('s.csv',['row','split'],[[0,'train'],[1,'train'],[2,'test']])
  with self.assertRaises(ValueError):dq.fit_preprocess(p,sp,['x'],'target','id')
 def test_duplicate_split_rows_refused(self):
  p=self.table('x.csv',['x','target'],[['1','2'],['2','4']]);sp=self.table('s.csv',['row','split'],[[0,'train'],[0,'test']])
  with self.assertRaises(ValueError):dq.fit_preprocess(p,sp,['x'],'target')
 def test_cli_no_overwrite_and_schema_failure_no_output(self):
  p=self.table('x.csv',['x'],[['1']]);r=subprocess.run([sys.executable,str(SCRIPTS/'data_quality.py'),'profile','--input',str(p),'--output',str(p)],capture_output=True,text=True);self.assertEqual(r.returncode,2);self.assertEqual(dq.load(p)[1][0]['x'],'1')
if __name__=='__main__':unittest.main()
