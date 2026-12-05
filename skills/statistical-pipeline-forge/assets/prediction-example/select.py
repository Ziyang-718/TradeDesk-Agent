"""Choose a candidate using validation labels; never receives final labels."""
import csv,json,os
from pathlib import Path
inputs=json.load(open(os.environ['SF_INPUTS']));models=json.load(open(inputs['candidates']))
with open(inputs['validation']) as f:rows=list(csv.DictReader(f))
errors={name:sum((float(r['y'])-model['intercept']-model['slope']*float(r['x']))**2 for r in rows)/len(rows) for name,model in models.items()}
name=min(errors,key=errors.get)
(Path(os.environ['SF_RUN_DIR'])/'selected.json').write_text(json.dumps({'name':name,'model':models[name],'validation_mse':errors}))
