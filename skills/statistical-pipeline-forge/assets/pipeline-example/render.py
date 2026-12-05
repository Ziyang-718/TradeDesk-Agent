"""Render from artifact values, no hardcoded statistical results."""
import html,json,os
from pathlib import Path
inputs=json.loads(Path(os.environ['SF_INPUTS']).read_text())
summary=json.loads(Path(inputs['summary']).read_text())
rows=''.join('<tr><th>'+html.escape(str(k))+'</th><td>'+html.escape(str(v))+'</td></tr>' for k,v in summary.items())
page='<!doctype html><meta charset="utf-8"><title>Synthetic descriptive example</title><h1>Descriptive summary</h1><p>Explicit synthetic data. No regression residual or coefficient files required.</p><table>'+rows+'</table>'
(Path(os.environ['SF_RUN_DIR'])/'summary.html').write_text(page,encoding='utf-8')
