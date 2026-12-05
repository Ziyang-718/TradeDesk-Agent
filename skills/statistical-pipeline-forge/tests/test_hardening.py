import csv,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import data_quality as dq
class Hardening(unittest.TestCase):
 def setUp(self):self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name)
 def tearDown(self):self.t.cleanup()
 def test_unknown_recipe_keys_rejected(self):
  with self.assertRaises(ValueError):dq.validate_recipe({'steps':[{'op':'number','column':'x','reason':'cast','erors':'missing'}]})
 def test_empty_data_does_not_bypass_bad_step(self):
  with self.assertRaises(ValueError):dq.validate_recipe({'steps':[{'op':'erase','column':'x','reason':'bad'}]})
 def test_duplicate_features_state_rejected(self):
  p=self.root/'x.csv';p.write_text('x\n4\n');state={'schema_version':1,'target':'y','features':['x','x'],'parameters':{'x':{'median':0,'mean':1,'scale':2}}}
  with self.assertRaises(ValueError):dq.transform(p,state)
 def test_transform_overflow_rejected(self):
  p=self.root/'x.csv';p.write_text('x\n1e308\n');state={'schema_version':1,'target':'y','features':['x'],'parameters':{'x':{'median':0,'mean':-1e308,'scale':1}}}
  with self.assertRaises(ValueError):dq.transform(p,state)
 def test_bool_parameters_rejected(self):
  p=self.root/'x.csv';p.write_text('x\n4\n');state={'schema_version':1,'target':'y','features':['x'],'parameters':{'x':{'median':False,'mean':0,'scale':True}}}
  with self.assertRaises(ValueError):dq.transform(p,state)
 def test_unclosed_quote_rejected(self):
  p=self.root/'x.csv';p.write_text('x\n"unterminated\n')
  with self.assertRaises(csv.Error):dq.load(p)
 def test_ledger_failure_rolls_back_table(self):
  p=self.root/'raw.csv';p.write_text('x\n1\n');out=self.root/'clean.csv'
  with patch.object(dq,'write_json',side_effect=OSError('injected disk failure')):
   with self.assertRaises(OSError):dq.clean_to_files(p,{'steps':[]},out,self.root/'ledger.json')
  self.assertFalse(out.exists());self.assertEqual(p.read_text(),'x\n1\n')
 def test_collision_at_publish_never_overwrites(self):
  import os
  p=self.root/'out.json';original_link=os.link
  def race(src,dst,*args,**kwargs):
   Path(dst).write_text('concurrent owner');return original_link(src,dst,*args,**kwargs)
  with patch('os.link',side_effect=race):
   with self.assertRaises(FileExistsError):dq.write_json(p,{'data':1})
  self.assertEqual(p.read_text(),'concurrent owner')
if __name__=='__main__':unittest.main()
