"""Exact full-file counts and online moments, bounded cardinality memory.

Does not offer exact quantiles, exact high-cardinality distincts, duplicate-row
counts, cleaning or aggregation. Numeric columns must be explicit.
"""
import csv,hashlib,math
from pathlib import Path

def digest(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def profile_stream(path,missing_tokens=('',),numeric_columns=(),distinct_limit=1000,max_rows=None):
 p=Path(path)
 if p.is_symlink() or not p.is_file() or p.suffix.lower() not in {'.csv','.tsv'}:raise ValueError('regular CSV/TSV required')
 if type(distinct_limit) is not int or not 0<=distinct_limit<=10000 or (max_rows is not None and (type(max_rows) is not int or max_rows<1)):raise ValueError('invalid streaming budget')
 if not isinstance(numeric_columns,(list,tuple)) or len(set(numeric_columns))!=len(numeric_columns):raise ValueError('unique explicit numeric columns required')
 before=digest(p);tokens=set(missing_tokens)|{''};n=0
 with p.open(newline='',encoding='utf-8-sig') as f:
  reader=csv.reader(f,delimiter='\t' if p.suffix.lower()=='.tsv' else ',',strict=True);head=next(reader,None)
  if not head or len(head)>1000 or len(set(head))!=len(head) or any(not h.strip() for h in head) or not set(numeric_columns)<=set(head):raise ValueError('invalid streaming header/numeric columns')
  states={c:{'missing':0,'whitespace_cells':0,'numeric_parse_failures':0,'numeric_n':0,'mean':0.,'m2':0.,'min':None,'max':None,'distinct':set(),'distinct_capped':False} for c in head}
  numeric=set(numeric_columns)
  for row in reader:
   if len(row)!=len(head):raise ValueError('ragged streaming CSV')
   n+=1
   if max_rows is not None and n>max_rows:raise ValueError('streaming row budget exceeded; no prefix result')
   for c,v in zip(head,row):
    s=states[c];s['whitespace_cells']+=v!=v.strip()
    if v in tokens:s['missing']+=1;continue
    if v not in s['distinct']:
     if len(s['distinct'])<distinct_limit:s['distinct'].add(v)
     else:s['distinct_capped']=True
    if c in numeric:
     try:
      value=float(v)
      if not math.isfinite(value):raise ValueError('nonfinite')
     except (ValueError,OverflowError):s['numeric_parse_failures']+=1;continue
     s['numeric_n']+=1;delta=value-s['mean'];s['mean']+=delta/s['numeric_n'];s['m2']+=delta*(value-s['mean']);s['min']=value if s['min'] is None else min(s['min'],value);s['max']=value if s['max'] is None else max(s['max'],value)
  columns={}
  for c,s in states.items():
   r={k:s[k] for k in ('missing','whitespace_cells')};r.update(unique_nonmissing_lower_bound=len(s['distinct']),unique_exact=not s['distinct_capped'])
   if c in numeric:
    count=s['numeric_n'];r.update(numeric_n=count,numeric_parse_failures=s['numeric_parse_failures'],mean=s['mean'] if count else None,sd=math.sqrt(max(0.,s['m2']/(count-1))) if count>1 else None,min=s['min'],max=s['max'])
    if any(isinstance(v,float) and not math.isfinite(v) for v in r.values()):raise ValueError('streaming numeric overflow')
   columns[c]=r
 if digest(p)!=before:raise ValueError('source changed during streaming scan')
 return {'schema_version':1,'source_sha256':before,'scope':'complete streaming scan; bounded distinct-value state, no sampling','n_rows':n,'n_columns':len(head),'columns':columns,'changes_applied':False,'not_computed':['quantiles','IQR flags','duplicate full rows'],'distinct_limit_per_column':distinct_limit}
