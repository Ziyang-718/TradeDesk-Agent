#!/usr/bin/env python3
"""Bounded CSV/TSV profiling, explicit cleaning, training-only preprocessing.
No model selection, automatic row deletion, remote I/O or third-party imports.
"""
import argparse,csv,hashlib,json,math,statistics,sys,os,tempfile
from contextlib import contextmanager
from pathlib import Path
MAX_BYTES=64*1024*1024
MAX_ROWS=100000
MAX_COLS=1000

from streaming_profile import digest,profile_stream
def load(path):
    p=Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size>MAX_BYTES:raise ValueError('regular bounded local file required')
    if p.suffix.lower() not in ('.csv','.tsv'):raise ValueError('only CSV/TSV is executable support')
    with p.open(newline='',encoding='utf-8-sig') as f:
        reader=csv.reader(f,delimiter='\t' if p.suffix.lower()=='.tsv' else ',',strict=True);head=next(reader,None)
        if not head or len(head)>MAX_COLS or len(set(head))!=len(head) or any(not h.strip() for h in head):raise ValueError('empty/duplicate/oversized header')
        rows=[]
        for row in reader:
            if len(row)!=len(head):raise ValueError('ragged record')
            if len(rows)>=MAX_ROWS:raise ValueError('row limit exceeded; no silent truncation')
            rows.append(dict(zip(head,row)))
    return head,rows

@contextmanager
def staged_file(path):
    """Private same-directory staging; caller owns final publication policy."""
    p=Path(path)
    p.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.'+p.name+'.',suffix='.tmp',dir=p.parent)
    tmp=Path(name)
    try:
        with os.fdopen(fd,'w',newline='',encoding='utf-8') as f:
            yield tmp,f
            f.flush()
            os.fsync(f.fileno())
    finally:
        tmp.unlink(missing_ok=True)

def write_json(path,obj):
    p=Path(path)
    if p.exists() or p.is_symlink():raise ValueError('output already exists')
    with staged_file(p) as (tmp,f):
        f.write(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
        f.flush();os.fsync(f.fileno())
        # Atomic exclusive publication. Unlike replace(), link() never clobbers a
        # destination created after the initial existence check. No unsafe fallback.
        os.link(tmp,p)

def write_table(path,head,rows):
    p=Path(path)
    if p.exists() or p.is_symlink():raise ValueError('output already exists')
    if p.suffix.lower() not in ('.csv','.tsv'):raise ValueError('output must be CSV/TSV')
    with staged_file(p) as (tmp,f):
        writer=csv.DictWriter(f,fieldnames=head,delimiter='\t' if p.suffix.lower()=='.tsv' else ',')
        writer.writeheader();writer.writerows(rows)
        f.flush();os.fsync(f.fileno());os.link(tmp,p)

def number(v):
    n=float(v)
    if not math.isfinite(n):raise ValueError('nonfinite numeric value')
    return n

def profile(path,missing_tokens=('',),entity=None,split=None):
    head,rows=load(path);tokens=set(missing_tokens)|{''};cols={}
    for c in head:
        vals=[r[c] for r in rows];present=[v for v in vals if v not in tokens];nums=[];invalid=0
        for v in present:
            try:nums.append(number(v))
            except (ValueError,OverflowError):invalid+=1
        st={'missing':len(vals)-len(present),'unique_nonmissing':len(set(present)),'whitespace_cells':sum(v!=v.strip() for v in vals),'numeric_parse_failures':invalid,'constant_nonmissing':bool(present) and len(set(present))==1}
        if nums and invalid==0:
            qs=statistics.quantiles(nums,n=4,method='inclusive') if len(nums)>1 else nums*3;iqr=qs[2]-qs[0]
            st.update(mean=statistics.mean(nums),sd=statistics.stdev(nums) if len(nums)>1 else None,median=statistics.median(nums),q1=qs[0],q3=qs[2],iqr_flags=sum(v<qs[0]-1.5*iqr or v>qs[2]+1.5*iqr for v in nums),numeric_n=len(nums))
        cols[c]=st
    result={'schema_version':1,'source_sha256':digest(path),'scope':'complete within hard limits; no sampling','n_rows':len(rows),'n_columns':len(head),'duplicate_full_rows':len(rows)-len({tuple(r[c] for c in head) for r in rows}),'columns':cols,'changes_applied':False,'warnings':['Flags do not establish data errors. Missingness mechanism and independence require design review.']}
    if (entity is None)!=(split is None):raise ValueError('entity and split must be supplied together')
    if entity is not None:
        if entity not in head or split not in head:raise ValueError('entity/split column absent')
        sets={};missing=0
        for r in rows:
            if r[entity] in tokens or r[split] in tokens:missing+=1;continue
            sets.setdefault(r[entity],set()).add(r[split])
        result['split_overlap']={'entities_in_multiple_splits':sum(len(v)>1 for v in sets.values()),'rows_missing_entity_or_split':missing,'entity_values_redacted':True}
    return result

def validate_recipe(recipe):
    if not isinstance(recipe,dict) or set(recipe)-{'schema_version','protected_columns','steps'} or type(recipe.get('schema_version',1)) is not int or recipe.get('schema_version',1)!=1 or not isinstance(recipe.get('steps',[]),list):raise ValueError('invalid cleaning recipe')
    protected=recipe.get('protected_columns',[])
    if not isinstance(protected,list) or not all(isinstance(c,str) and c for c in protected) or len(set(protected))!=len(protected):raise ValueError('invalid protected columns')
    allowed={'trim':set(),'missing_codes':{'values'},'map':{'mapping','unknown'},'number':{'errors','thousands'},'date':{'format'}}
    for step in recipe.get('steps',[]):
        if not isinstance(step,dict) or not isinstance(step.get('column'),str) or not step['column'] or not isinstance(step.get('reason'),str) or not step['reason'].strip():raise ValueError('invalid cleaning step or missing reason')
        op=step.get('op')
        if not isinstance(op,str) or op not in allowed or set(step)-({'op','column','reason'}|allowed[op]):raise ValueError('unknown cleaning operation or key')
        if op=='missing_codes' and (not isinstance(step.get('values'),list) or not all(isinstance(v,str) for v in step['values'])):raise ValueError('missing codes must be an explicit string list')
        if op=='map' and (not isinstance(step.get('mapping'),dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in step['mapping'].items()) or step.get('unknown','keep') not in ('keep','raise')):raise ValueError('invalid category map')
        if op=='number' and (step.get('errors','raise') not in ('raise','missing') or ('thousands' in step and step['thousands'] not in (',',' '))):raise ValueError('invalid numeric conversion policy')
        if op=='date' and (not isinstance(step.get('format'),str) or not step['format']):raise ValueError('explicit date format required')

def clean(path,recipe):
    validate_recipe(recipe)
    head,rows=load(path);n_input=len(rows);ledger=[];protected=set(recipe.get('protected_columns',[]))
    for step in recipe.get('steps',[]):
        if not isinstance(step.get('reason'),str) or not step['reason'].strip():raise ValueError('each cleaning step requires reason')
        op=step.get('op');c=step.get('column')
        if c not in head:raise ValueError('cleaning column absent')
        if c in protected:raise ValueError('protected column cannot be transformed')
        changed=[]
        if op not in ('trim','missing_codes','map','number','date'):raise ValueError('unsupported cleaning operation; learned/drop/cap actions are not implicit')
        if op=='number' and step.get('errors','raise') not in ('raise','missing'):raise ValueError('invalid conversion error policy')
        for i,r in enumerate(rows):
            old=r[c];new=old
            if op=='trim':new=old.strip()
            elif op=='missing_codes':
                if old in step.get('values',[]):new=''
            elif op=='map':
                if old in step['mapping']:new=str(step['mapping'][old])
                elif step.get('unknown','keep')=='raise':raise ValueError('unmapped category')
            elif op=='number' and old!='':
                try:
                    v=old
                    if 'thousands' in step:
                        sep=step['thousands']
                        if sep not in (',',' '):raise ValueError('invalid thousands separator')
                        # grouping must be validated explicitly; never strip arbitrary characters
                        import re
                        if not re.fullmatch(r'[+-]?(?:\d{1,3}(?:'+re.escape(sep)+r'\d{3})+|\d+)(?:\.\d+)?',v):raise ValueError('invalid numeric grouping')
                        v=v.replace(sep,'')
                    new=format(number(v),'.17g')
                except (ValueError,OverflowError):
                    if step.get('errors','raise')=='missing':new=''
                    else:raise ValueError('numeric parse failed; raw value redacted')
            elif op=='date' and old!='':
                from datetime import datetime
                new=datetime.strptime(old,step['format']).date().isoformat()
            if new!=old:changed.append(i)
            r[c]=new
        ledger.append({'op':op,'column':c,'reason':step['reason'],'cells_changed':len(changed),'source_row_indices':changed,'raw_values_recorded':False})
    return head,rows,{'schema_version':1,'input_sha256':digest(path),'recipe_sha256':hashlib.sha256(json.dumps(recipe,sort_keys=True).encode()).hexdigest(),'n_input':n_input,'n_output':len(rows),'rows_deleted':0,'steps':ledger}

def fit_preprocess(path,splits,features,target,entity=None,split_axis=None,time_column=None,as_of_column=None):
    head,rows=load(path);sh,sr=load(splits)
    if sh!=['row','split'] or len(sr)!=len(rows):raise ValueError('split assignment schema or count mismatch')
    assignments={}
    for r in sr:
        i=int(r['row'])
        if i<0 or i>=len(rows) or i in assignments or r['split'] not in ('train','validation','inference','test'):raise ValueError('invalid split assignment')
        assignments[i]=r['split']
    if set(assignments)!=set(range(len(rows))):raise ValueError('incomplete split assignment')
    if target not in head or not features or len(set(features))!=len(features) or target in features or any(c not in head for c in features):raise ValueError('invalid feature/target contract')
    if split_axis not in (None,'entity','time','both'):raise ValueError('invalid split axis')
    if split_axis in ('entity','both') and entity is None:raise ValueError('entity column required for declared split axis')
    if split_axis in ('time','both') and time_column is None:raise ValueError('time column required for temporal split')
    if entity is not None:
        if entity not in head or entity in features or entity==target:raise ValueError('invalid entity column')
        memberships={}
        for i,r in enumerate(rows):
            if not r[entity]:raise ValueError('missing entity identifier')
            memberships.setdefault(r[entity],set()).add(assignments[i])
        if split_axis!='time' and any(len(v)>1 for v in memberships.values()):raise ValueError('entity overlap across splits')
    from preprocessing_time import describe_time
    time_summary=describe_time(rows,assignments,split_axis,time_column,as_of_column)
    train=[i for i in range(len(rows)) if assignments[i]=='train']
    if len(train)<2:raise ValueError('insufficient training rows')
    params={}
    for c in features:
        ns=[number(rows[i][c]) for i in train if rows[i][c]!='']
        if not ns:raise ValueError('training feature entirely missing')
        median=statistics.median(ns);filled=[median if rows[i][c]=='' else number(rows[i][c]) for i in train];mean=statistics.mean(filled);sd=statistics.pstdev(filled)
        params[c]={'median':median,'mean':mean,'scale':sd if sd>0 else 1.,'constant_training':sd==0}
    return {'schema_version':1,'method':'train-median then train-population-sd scaling','features':features,'target':target,'parameters':params,'entity_column':entity,'entity_overlap_checked':entity is not None,'entity_separation_enforced':entity is not None and split_axis!='time','split_axis':split_axis,'time_audit':time_summary,'training_rows':train,'training_rows_sha256':hashlib.sha256(json.dumps(train).encode()).hexdigest(),'source_sha256':digest(path),'split_sha256':digest(splits),'warning':'single imputation is prediction preprocessing; it does not propagate missing-data uncertainty for inference'}

def validate_state(state):
    if not isinstance(state,dict) or type(state.get('schema_version')) is not int or state['schema_version']!=1:raise ValueError('invalid preprocessing version')
    features=state.get('features');target=state.get('target');params=state.get('parameters')
    if not isinstance(features,list) or not features or not all(isinstance(c,str) and c for c in features) or len(set(features))!=len(features):raise ValueError('invalid feature list')
    if not isinstance(target,str) or not target or target in features or not isinstance(params,dict) or set(params)!=set(features):raise ValueError('invalid preprocessing contract')
    for p in params.values():
        if not isinstance(p,dict) or not {'median','mean','scale'}<=set(p):raise ValueError('incomplete feature parameters')
        for key in ('median','mean','scale'):
            if type(p[key]) not in (int,float) or not math.isfinite(p[key]):raise ValueError('parameters must be finite JSON numbers, not bool/string')
        if p['scale']<=0:raise ValueError('invalid scale')

def transform(path,state):
    validate_state(state)
    head,rows=load(path)
    for c in state['features']:
        if c not in head:raise ValueError('required feature absent')
        p=state['parameters'][c]
        for r in rows:
            value=((p['median'] if r[c]=='' else number(r[c]))-p['mean'])/p['scale']
            if not math.isfinite(value):raise ValueError('nonfinite transformed value')
            r[c]=format(value,'.17g')
    return head,rows

def clean_to_files(source,recipe,output,ledger_path):
    """Ledger is the completion marker; roll back our table on synchronous failure.

    This is not a cross-file transaction under crash/power loss. Downstream must
    require both files and verify the ledger output hash before consuming a table.
    """
    output=Path(output);ledger_path=Path(ledger_path)
    if output.resolve()==ledger_path.resolve() or ledger_path.exists() or ledger_path.is_symlink():raise ValueError('new distinct ledger required')
    head,rows,ledger=clean(source,recipe)
    write_table(output,head,rows)
    identity=output.stat()
    try:
        ledger['output_sha256']=digest(output)
        write_json(ledger_path,ledger)
    except Exception:
        if output.exists() and not output.is_symlink():
            current=output.stat()
            if (current.st_dev,current.st_ino)==(identity.st_dev,identity.st_ino):output.unlink()
        raise

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('action',choices=['profile','profile-stream','clean','fit-preprocess','transform']);ap.add_argument('--input',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);ap.add_argument('--recipe',type=Path);ap.add_argument('--ledger',type=Path);ap.add_argument('--splits',type=Path);ap.add_argument('--features',nargs='+');ap.add_argument('--target');ap.add_argument('--state',type=Path);ap.add_argument('--entity');ap.add_argument('--split-column');ap.add_argument('--numeric-columns',nargs='*',default=[]);ap.add_argument('--split-axis',choices=['entity','time','both']);ap.add_argument('--time-column');ap.add_argument('--as-of-column');ap.add_argument('--missing-token',action='append',default=[]);a=ap.parse_args()
    try:
        if a.output.resolve()==a.input.resolve() or a.output.exists():raise ValueError('input overwrite/existing output refused')
        if a.action=='profile-stream':write_json(a.output,profile_stream(a.input,a.missing_token,a.numeric_columns))
        elif a.action=='profile':write_json(a.output,profile(a.input,a.missing_token,a.entity,a.split_column))
        elif a.action=='clean':
            if not a.recipe or not a.ledger or a.ledger.exists() or a.ledger.resolve() in {a.input.resolve(),a.output.resolve(),a.recipe.resolve()}:raise ValueError('distinct new ledger and recipe required')
            clean_to_files(a.input,json.loads(a.recipe.read_text()),a.output,a.ledger)
        elif a.action=='fit-preprocess':
            if not a.splits or not a.features or not a.target:raise ValueError('split/features/target required')
            write_json(a.output,fit_preprocess(a.input,a.splits,a.features,a.target,a.entity,a.split_axis,a.time_column,a.as_of_column))
        else:
            if not a.state:raise ValueError('state required')
            h,r=transform(a.input,json.loads(a.state.read_text()));write_table(a.output,h,r)
        print(json.dumps({'status':'succeeded','action':a.action}))
    except Exception as e:
        print(json.dumps({'status':'failed','error_type':type(e).__name__,'reason':'Input, recipe, split or output contract violated; inspect locally; raw values withheld'}));return 2
    return 0
if __name__=='__main__':raise SystemExit(main())
