"""Explicit synthetic example: structural profile, no cleaning decisions."""
import csv,json,os
from pathlib import Path
inputs=json.loads(Path(os.environ['SF_INPUTS']).read_text())
with Path(inputs['raw']).open(newline='') as f:
    reader=csv.DictReader(f)
    rows=list(reader)
result={'n_rows':len(rows),'columns':reader.fieldnames,'synthetic':True}
(Path(os.environ['SF_RUN_DIR'])/'profile.json').write_text(json.dumps(result))
