"""Synthetic OLS adapter: stdlib only; not an inference/production model."""
import csv,json,math,os
from pathlib import Path
p=Path(os.environ['SF_RUN_DIR'])
with open(os.environ['SF_DATA'],newline='',encoding='utf-8-sig') as f:
    r=csv.DictReader(f)
    if r.fieldnames!=['x','y']: raise ValueError('schema mismatch')
    data=[(float(row['x']),float(row['y'])) for row in r]
if len(data)<10 or not all(math.isfinite(v) for row in data for v in row): raise ValueError('invalid data')
train=[row for i,row in enumerate(data) if i%5!=0]; test=[row for i,row in enumerate(data) if i%5==0]
xbar=sum(x for x,y in train)/len(train); ybar=sum(y for x,y in train)/len(train)
sxx=sum((x-xbar)**2 for x,y in train)
if sxx<=0: raise ValueError('singular design')
b=sum((x-xbar)*(y-ybar) for x,y in train)/sxx;a=ybar-b*xbar
res=[(y,a+b*x,y-a-b*x) for x,y in test]
(p/'metrics.json').write_text(json.dumps({'n_train':len(train),'n_test':len(test),'rmse':math.sqrt(sum(r*r for y,pred,r in res)/len(res))}),encoding='utf-8')
for name,head,rows in [('coefficients.csv',['term','estimate'],[('intercept',a),('x',b)]),('residuals.csv',['observed','predicted','residual'],res)]:
    with (p/name).open('w',newline='',encoding='utf-8') as f:
        w=csv.writer(f);w.writerow(head);w.writerows(rows)
