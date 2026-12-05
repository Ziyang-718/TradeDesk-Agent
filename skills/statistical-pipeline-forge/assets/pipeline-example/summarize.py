"""Synthetic descriptive pipeline: mean and sample variance, no inference."""
import csv,json,os,statistics
from pathlib import Path
inputs=json.loads(Path(os.environ['SF_INPUTS']).read_text())
params=json.loads(Path(os.environ['SF_PARAMS']).read_text())
with Path(inputs['raw']).open(newline='') as f:
    values=[float(r[params['column']]) for r in csv.DictReader(f)]
profile=json.loads(Path(inputs['profile']).read_text())
assert len(values)==profile['n_rows']
result={'n':len(values),'mean':statistics.mean(values),'variance':statistics.variance(values),'column':params['column'],'scope':'synthetic descriptive summary; not population inference'}
(Path(os.environ['SF_RUN_DIR'])/'summary.json').write_text(json.dumps(result,allow_nan=False))
