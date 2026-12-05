"""Synthetic OLS/mean candidate fit; only development labels are delivered."""
import csv,json,os
from pathlib import Path
inputs=json.load(open(os.environ['SF_INPUTS']))
with open(inputs['train']) as f:rows=list(csv.DictReader(f))
x=[float(r['x']) for r in rows];y=[float(r['y']) for r in rows]
mx=sum(x)/len(x);my=sum(y)/len(y);slope=sum((a-mx)*(b-my) for a,b in zip(x,y))/sum((a-mx)**2 for a in x)
models={'linear':{'intercept':my-slope*mx,'slope':slope},'mean':{'intercept':my,'slope':0}}
(Path(os.environ['SF_RUN_DIR'])/'candidates.json').write_text(json.dumps(models))
