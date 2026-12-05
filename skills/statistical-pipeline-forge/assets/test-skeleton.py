"""Executable contract examples, NOT tests of the project's custom model.

Extend these with the project's actual feature builder, split code and frozen
predictions. Helper copies are pinned at init; they are not auto-updated.
"""
import csv,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'_forge'))
import data_quality as dq
from numeric_checks import check_rmse
from study_guard import validate_protocol

class SafetyContracts(unittest.TestCase):
 def table(self,root,name,head,rows):
  p=root/name
  with p.open('w',newline='') as f:w=csv.writer(f);w.writerow(head);w.writerows(rows)
  return p
 def preprocess(self,root,entities=('A','B','C'),values=(1,3,1000)):
  raw=self.table(root,'raw.csv',['id','x','y'],[[e,x,0] for e,x in zip(entities,values)]);splits=self.table(root,'splits.csv',['row','split'],[[0,'train'],[1,'train'],[2,'test']]);return dq.fit_preprocess(raw,splits,['x'],'y','id')
 def test_temporal_split_rejects_future_training_rows(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t);raw=self.table(root,'raw.csv',['x','y','date'],[[1,0,'2020-02-01'],[2,0,'2020-02-02'],[3,0,'2020-01-01']]);split=self.table(root,'splits.csv',['row','split'],[[0,'train'],[1,'train'],[2,'test']])
   with self.assertRaises(ValueError):dq.fit_preprocess(raw,split,['x'],'y',split_axis='time',time_column='date')
 def test_entity_overlap_is_rejected(self):
  with tempfile.TemporaryDirectory() as t:
   with self.assertRaises(ValueError):self.preprocess(Path(t),entities=('A','B','A'))
 def test_heldout_values_do_not_fit_scaler(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t);a=self.preprocess(root);b=self.preprocess(root,values=(1,3,-999999));self.assertEqual(a['parameters'],b['parameters']);self.assertEqual(a['parameters']['x']['mean'],2)
 def test_forged_rmse_is_rejected(self):
  with self.assertRaises(ValueError):check_rmse(0,[1,2])

if __name__=='__main__':unittest.main()
