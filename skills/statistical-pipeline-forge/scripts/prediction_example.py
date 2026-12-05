"""Install an explicit small synthetic forecast protocol demonstration."""
import csv,json,shutil
from datetime import datetime,timedelta,timezone
from pathlib import Path
from study_guard import checksum

def install(project,ident,assets):
 root=Path(project);raw=root/'data/raw';stages=root/'src/stages';stages.mkdir(exist_ok=True)
 def save(path,obj):path.write_text(json.dumps(obj,indent=2))
 def table(name,rows):
  with (raw/name).open('w',newline='') as f:
   w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 def iso(d):return d.isoformat().replace('+00:00','Z')
 cutoff=datetime(2020,2,1,tzinfo=timezone.utc);obs=[];av=[];train=[];validation=[];features=[];labels=[]
 for split,n,base in [('train',6,datetime(2020,1,1,tzinfo=timezone.utc)),('validation',3,datetime(2020,1,20,tzinfo=timezone.utc)),('test',3,cutoff)]:
  for i in range(n):
   key=f'{split}-{i}';origin=base+(timedelta(days=i) if split!='test' else timedelta());x=i+1;y=1+2*x
   obs.append({'prediction_id':key,'entity_id':key,'split':split,'fold':'f1','prediction_at':iso(origin),'target_start':iso(origin),'target_end':iso(origin+timedelta(days=1)),'label_available_at':iso(origin+timedelta(days=1,hours=1))})
   previous=iso(origin-timedelta(days=1));av.append({'prediction_id':key,'feature':'x','feature_time':previous,'available_at':previous,'vintage_at':previous,'label_source_split':'none'})
   if split=='test':features.append({'prediction_id':key,'x':x});labels.append({'prediction_id':key,'y':y})
   else:(train if split=='train' else validation).append({'prediction_id':key,'x':x,'y':y})
 for name,data in [('train.csv',train),('validation.csv',validation),('test_features.csv',features),('test_labels.csv',labels),('observations.csv',obs),('availability.csv',av)]:table(name,data)
 protocol={'schema_version':1,'task':'spatiotemporal_forecast','question':'Synthetic unseen-entity next-day prediction demonstration','target':{'name':'y','unit':'synthetic units','horizon_seconds':86400},'observation_unit':'synthetic entity-day','split':{'scheme':'space_time','entity_column':'entity_id','time_column':'prediction_at'},'availability_policy':'as_of','vintage_policy':'as_released','features':[{'name':'x','kind':'observed','lag_seconds':86400,'future_window_seconds':0,'uses_labels':False}],'primary_metrics':[{'name':'rmse','unit':'synthetic units'},{'name':'mae','unit':'synthetic units'}],'baseline':'training mean','assumptions':['All observations and publication times are generated synthetic values'],'scope':'Contract demo only; not a real forecasting result','fold_cutoffs':{'f1':iso(cutoff)}}
 save(root/'config/study.json',protocol);save(root/'analysis-plan.json',protocol)
 sources={}
 for name,file,access in [('train','train.csv','development'),('validation','validation.csv','development'),('test-features','test_features.csv','public'),('test-labels','test_labels.csv','final-labels'),('observations','observations.csv','mixed-labels'),('availability','availability.csv','public')]:sources[name]={'path':'data/raw/'+file,'sha256':checksum(raw/file),'access':access}
 def product(path,access,contract='file-v1'):return {'path':path,'access':access,'contract':{'type':contract}}
 definitions=[{'id':'fit','role':'fit','inputs':{'train':{'source':'train'}},'products':{'candidates':product('candidates.json','development','json-v1')}},{'id':'select','role':'select','needs':['fit'],'inputs':{'candidates':{'stage':'fit','product':'candidates'},'validation':{'source':'validation'}},'products':{'selected':product('selected.json','development','json-v1')}},{'id':'evaluate','role':'evaluate','needs':['select'],'inputs':{'selected':{'stage':'select','product':'selected'},'features':{'source':'test-features'},'labels':{'source':'test-labels'}},'products':{'metrics':product('metrics.json','final-labels','json-v1'),'predictions':product('predictions.csv','final-labels','table-v1')}},{'id':'render','role':'report','needs':['evaluate'],'inputs':{'metrics':{'stage':'evaluate','product':'metrics'}},'products':{'report':product('summary.html','final-labels')}}]
 for s in definitions:
  script='render.py' if s['id']=='render' else s['id']+'.py';s.update(engine='python',entrypoint='src/stages/'+script);shutil.copyfile(assets/'prediction-example'/script,stages/script)
 save(root/'config/pipeline.json',{'schema_version':1,'id':ident,'sources':sources,'study':{'protocol':'config/study.json','observations':'observations','availability':'availability'},'stages':definitions})
 save(root/'data-sources.json',{'synthetic':True,'source':'explicit generated prediction contract example','sources':sources})
 config=json.loads((root/'experiment.json').read_text());config.update(mode='research');save(root/'experiment.json',config)
