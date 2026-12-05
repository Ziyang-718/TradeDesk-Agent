"""Read frozen selection before opening final labels; independent final scoring."""
import csv,json,math,os
from pathlib import Path
inputs=json.load(open(os.environ['SF_INPUTS']));selected=json.load(open(inputs['selected']));m=selected['model']
with open(inputs['features']) as f:features=list(csv.DictReader(f))
predictions={r['prediction_id']:m['intercept']+m['slope']*float(r['x']) for r in features}
with open(inputs['labels']) as f:labels=list(csv.DictReader(f))
assert len(predictions)==len(labels) and set(predictions)=={r['prediction_id'] for r in labels}
residuals=[float(r['y'])-predictions[r['prediction_id']] for r in labels];out=Path(os.environ['SF_RUN_DIR'])
(out/'metrics.json').write_text(json.dumps({'synthetic':True,'selected':selected['name'],'n_test':len(labels),'rmse':math.sqrt(sum(r*r for r in residuals)/len(labels)),'mae':sum(abs(r) for r in residuals)/len(labels),'unit':'synthetic units','scope':'contract demonstration, not scientific or production validation'}))
with (out/'predictions.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['prediction_id','observed','predicted'])
 for r in labels:w.writerow([r['prediction_id'],r['y'],predictions[r['prediction_id']]])
