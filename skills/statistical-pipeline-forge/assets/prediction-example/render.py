import html,json,os
from pathlib import Path
inputs=json.load(open(os.environ['SF_INPUTS']));metrics=json.load(open(inputs['metrics']))
(Path(os.environ['SF_RUN_DIR'])/'summary.html').write_text('<!doctype html><meta charset="utf-8"><h1>Synthetic point-in-time prediction example</h1><p>Input/role/protocol demonstration only. Not scientific certification or deployment.</p><pre>'+html.escape(json.dumps(metrics,indent=2))+'</pre>')
