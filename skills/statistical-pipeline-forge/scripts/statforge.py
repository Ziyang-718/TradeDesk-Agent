#!/usr/bin/env python3
"""Small explicit experiment manager. Trusted pipelines only; not a sandbox."""
import argparse, contextlib, csv, hashlib, html, json, math, os, platform, re
import shutil, subprocess, sys, time, uuid
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
from analysis_context import inspect_plan,boundary_html
from numeric_checks import ArtifactRefused,SubprocessFailed,check_rmse,failure
from streaming_profile import digest
def write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_name(p.name + '.' + uuid.uuid4().hex + '.tmp')
    t.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    t.replace(p)
def read(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def slug(s):
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,62}', s): raise ValueError('invalid experiment id')
    return s
@contextlib.contextmanager
def lock(w):
    p = w / '.registry.lock'
    fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try: yield
    finally: os.close(fd); p.unlink()
def resolve(w, ident):
    slug(ident)
    entry = read(w / 'registry.json')['experiments'][ident]
    p = (w / entry).resolve()
    if not p.is_relative_to(w) or p == w: raise ValueError('experiment path escapes workspace')
    c = read(p / 'experiment.json')
    if c['id'] != ident or c['engine'] not in ('python', 'r'): raise ValueError('invalid experiment contract')
    return p, c

def init(w, ident, engine, pipeline_example=False, prediction_example=False):
    if pipeline_example and prediction_example: raise ValueError('choose one explicit example')
    if prediction_example and engine != 'python': raise ValueError('prediction example is Python only; R is not substituted')
    slug(ident); w.mkdir(parents=True, exist_ok=True)
    with lock(w):
        rp = w / 'registry.json'
        reg = read(rp) if rp.exists() else {'schema_version': 1, 'experiments': {}}
        if ident in reg['experiments']: raise ValueError('experiment already registered')
        p = w / 'experiments' / ident
        p.mkdir(parents=True, exist_ok=False)
        try:
            for d in ['data/raw', 'data/derived', 'runs', 'reports', 'contracts', 'config', 'tests', 'src']:
                (p / d).mkdir(parents=True, exist_ok=True)
            (p / '.env').write_text('', encoding='utf-8'); (p / '.env').chmod(0o600)
            (p / '.env.example').write_text('# Literal KEY=value only; local secrets never enter reports\n', encoding='utf-8')
            (p / '.gitignore').write_text('.env\n.env.*\n!.env.example\n.venv/\n.runtime/\nreplays/\nrenv/library/\nrenv/staging/\ndata/\nruns/\nreports/\n__pycache__/\n', encoding='utf-8')
            shutil.copyfile(ASSETS / 'analysis-plan.json', p / 'analysis-plan.json')
            plan = read(p / 'analysis-plan.json'); plan['experiment_id'] = ident; write(p / 'analysis-plan.json', plan)
            shutil.copyfile(ASSETS / ('pipeline.py' if engine == 'python' else 'pipeline.R'), p / 'src' / ('pipeline.py' if engine == 'python' else 'pipeline.R'))
            with (p / 'data/raw/demo.csv').open('w', newline='', encoding='utf-8') as f:
                wr = csv.writer(f); wr.writerow(['x','y'])
                for i in range(60):
                    x = i / 10; wr.writerow([x, 1 + 2*x + 0.3*math.sin(i)])
            write(p / 'data-sources.json', {'synthetic': True, 'source': 'deterministic OLS interface demonstration', 'path': 'data/raw/demo.csv', 'sha256': digest(p/'data/raw/demo.csv'), 'license': 'generated synthetic data'})
            write(p / 'experiment.json', {'schema_version':1,'id':ident,'engine':engine,'mode':'demo','seed':2026,'inherited_env':[],'dag':[['source','split'],['split','fit'],['fit','evaluate'],['evaluate','report']]})
            if engine == 'python':
                (p/'pyproject.toml').write_text('[project]\nname = "'+ident+'"\nversion = "0.1.0"\nrequires-python = ">=3.11"\ndependencies = []\n', encoding='utf-8')
            else:
                (p/'config/restore.R').write_text('if (!requireNamespace("renv", quietly=TRUE)) stop("Install renv explicitly first")\nif (!file.exists("renv.lock")) stop("No lockfile: initialize and snapshot during development")\nrenv::restore(prompt=FALSE)\n', encoding='utf-8')
            if pipeline_example:
                target=p/'src'/'stages';target.mkdir()
                for script in ('profile.py','summarize.py','render.py'):
                    shutil.copyfile(ASSETS/'pipeline-example'/script,target/script)
                specification={'schema_version':1,'id':'synthetic-descriptive','sources':{'raw':{'path':'data/raw/demo.csv','sha256':digest(p/'data/raw/demo.csv')}},'stages':[
                    {'id':'profile','engine':'python','entrypoint':'src/stages/profile.py','inputs':{'raw':{'source':'raw'}},'products':{'profile':{'path':'profile.json','contract':{'type':'json-v1','required_keys':['n_rows','columns','synthetic']}}}},
                    {'id':'summarize','needs':['profile'],'engine':'python','entrypoint':'src/stages/summarize.py','params':{'column':'y'},'inputs':{'raw':{'source':'raw'},'profile':{'stage':'profile','product':'profile'}},'products':{'summary':{'path':'summary.json','contract':{'type':'json-v1','required_keys':['n','mean','variance']}}}},
                    {'id':'render','needs':['summarize'],'engine':'python','entrypoint':'src/stages/render.py','inputs':{'summary':{'stage':'summarize','product':'summary'}},'products':{'report':{'path':'summary.html','contract':{'type':'file-v1'}}}}
                ]}
                write(p/'config/pipeline.json',specification)
            if prediction_example:
                from prediction_example import install
                install(p, ident, ASSETS)
            skeleton=p/'tests'/'test_safety_contracts.py'
            shutil.copyfile(ASSETS/'test-skeleton.py',skeleton)
            helpers=p/'tests'/'_forge';helpers.mkdir()
            for helper in ('data_quality.py','streaming_profile.py','preprocessing_time.py','study_guard.py','numeric_checks.py'):
                shutil.copyfile(Path(__file__).parent/helper,helpers/helper)
            subprocess.run(['git','init','--quiet',str(p)], check=True, capture_output=True)
            reg['experiments'][ident] = p.relative_to(w).as_posix(); write(rp, reg)
        except Exception:
            shutil.rmtree(p); raise
    return {'id':ident,'path':str(p),'status':'initialized','mode':'research' if prediction_example else 'demo'}

def env_for(p, c):
    # Fresh dictionary: no cross-experiment mutation or implicit secrets.
    keys = {'PATH','SystemRoot','WINDIR','COMSPEC','PATHEXT','TMP','TEMP','TMPDIR','LANG','LC_ALL'}
    keys.update(c.get('inherited_env', []))
    out = {k:os.environ[k] for k in keys if k in os.environ}
    reserved = {'SF_RUN_DIR','SF_DATA','SF_SEED','PYTHONPATH','PYTHONHOME','R_PROFILE_USER','R_ENVIRON_USER','R_LIBS','R_LIBS_USER','R_LIBS_SITE','SF_INPUTS','SF_PARAMS','SF_STAGE_ID','SF_PROJECT_ROOT','SF_CODE_ROOT','SF_STUDY_PROTOCOL','SF_AUX'}
    for line in (p/'.env').read_text(encoding='utf-8-sig').splitlines():
        line=line.strip()
        if not line or line.startswith('#'): continue
        k, sep, v = line.partition('=')
        if not sep or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', k) or k in reserved:
            raise ValueError('invalid or reserved .env key')
        if len(v)>=2 and v[0]==v[-1] and v[0] in "\"'": v=v[1:-1]
        out[k]=v
    for key,subdir in (('TMPDIR','tmp'),('TMP','tmp'),('TEMP','tmp'),('XDG_CACHE_HOME','cache')):
        if key not in out:
            root=p/'.runtime';root.mkdir(mode=0o700,exist_ok=True)
            folder=root/subdir
            if root.is_symlink() or folder.is_symlink():raise ValueError('runtime directory cannot be symlink')
            folder.mkdir(mode=0o700,exist_ok=True);out[key]=str(folder)
    return out

def runtime(p, c, args):
    if c['engine']=='r': return args.rscript or shutil.which('Rscript')
    local=p/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    return args.python or (str(local) if local.exists() else sys.executable)
def git_state(p):
    def g(*args):
        r=subprocess.run(['git','-C',str(p),*args],capture_output=True,text=True)
        return r.stdout.strip() if r.returncode==0 else None
    return {'commit':g('rev-parse','HEAD'),'dirty':bool(g('status','--porcelain'))}
def doctor(p,c,args):
    exe=runtime(p,c,args)
    ok=False; version=None
    if exe:
        try:
            r=subprocess.run([exe,'--version'],capture_output=True,text=True,timeout=10)
            ok=r.returncode==0; version=(r.stdout or r.stderr).strip()
        except (OSError,subprocess.TimeoutExpired): pass
    result={'id':c['id'],'runtime_available':ok,'runtime_version':version,'os':platform.system(),'arch':platform.machine(),'mode':c['mode'],'lock_present':(p/('uv.lock' if c['engine']=='python' else 'renv.lock')).exists(),'production_ready':False}
    audit=inspect_plan(p/'analysis-plan.json');result.update(plan_declared=audit['plan_declared'],plan_missing_fields=audit['missing_fields'])
    result['recommended_workflow']='plan/run-pipeline; use study for prediction' if (p/'config/pipeline.json').exists() else 'bind/run only for simple regression; use --pipeline-example or --prediction-example for staged work'
    result['warnings']=['No automatic source-code literal-table discovery; register auxiliary inputs explicitly.']+([] if audit['plan_declared'] else [audit['warning']])
    source_info=read(p/'data-sources.json') if (p/'data-sources.json').is_file() else {}
    auxiliary=source_info.get('auxiliary_sources',[])
    result['auxiliary_sources_registered']=len(auxiliary)
    result['auxiliary_provenance_complete']=all(v.get(k) not in (None,'unknown','') for v in auxiliary for k in ('uri','license','version')) if auxiliary else None
    if auxiliary and not result['auxiliary_provenance_complete']:result['warnings'].append('Auxiliary bytes are pinned, but URI/license/version are incompletely declared.')
    if getattr(args,'smoke',False):
        if ok:
            from runtime_smoke import smoke
            result['smoke']=smoke(p,c['engine'],exe,env_for(p,c))
        else:result['smoke']={'status':'blocked','reason':'requested runtime unavailable'}
    return result

def output_file(out, name):
    q=out/name
    if q.is_symlink() or not q.is_file() or any(parent.is_symlink() for parent in q.parents if parent!=out and parent.is_relative_to(out)):
        raise ArtifactRefused('output must be a regular run-local file')
    return q

def output_csv(out, name):
    with output_file(out,name).open(newline='',encoding='utf-8-sig') as f:
        records=list(csv.reader(f,strict=True))
    if not records or not records[0] or len(set(records[0]))!=len(records[0]): raise ValueError('invalid output CSV header')
    head=records[0]
    if any(len(row)!=len(head) for row in records[1:]): raise ValueError('ragged output CSV')
    return head,[dict(zip(head,row)) for row in records[1:]]

def run_artifacts(out, input_name, executed):
    artifacts={}
    for q in sorted(out.rglob('*')):
        if q.is_symlink() or not (q.is_dir() or q.is_file()): raise ArtifactRefused('nonregular run output refused')
        relative=q.relative_to(out)
        if q.is_file() and q!=executed and relative.parts[0] not in ('src','metadata','private-logs','auxiliary','aux-inputs.json',input_name,'manifest.json'):
            artifacts[relative.as_posix()]=digest(q)
    return artifacts

def validate_outputs(out):
    m=read(output_file(out,'metrics.json'))
    if set(m) != {'n_train','n_test','rmse'}: raise ValueError('invalid metrics contract')
    if not isinstance(m['rmse'],(float,int)) or not math.isfinite(m['rmse']) or m['rmse']<0: raise ValueError('invalid rmse')
    if any(not isinstance(m[k],int) or m[k]<=0 for k in ['n_train','n_test']): raise ValueError('invalid counts')
    head,rows=output_csv(out,'residuals.csv')
    if head != ['observed','predicted','residual']: raise ValueError('invalid residual contract')
    if len(rows)!=m['n_test']: raise ValueError('residual count mismatch')
    for row in rows:
        y,pred,res=(float(row[k]) for k in head)
        if not all(math.isfinite(v) for v in (y,pred,res)) or not math.isclose(y-pred,res,abs_tol=1e-7): raise ValueError('invalid residual')
    check_rmse(m['rmse'],(float(r['residual']) for r in rows))
    chead,co=output_csv(out,'coefficients.csv')
    if chead!=['term','estimate'] or {x['term'] for x in co}!={'intercept','x'} or len(co)!=2: raise ValueError('invalid coefficient contract')
    if not all(math.isfinite(float(x['estimate'])) for x in co): raise ValueError('invalid coefficient estimate')
    return m,rows

def local_file(p, relative):
    q=p / relative
    if Path(relative).is_absolute() or '..' in Path(relative).parts or q.is_symlink(): raise ValueError('invalid experiment-relative path')
    q=q.resolve()
    if not q.is_relative_to(p.resolve()) or not q.is_file(): raise ValueError('file outside experiment or absent')
    return q

def bind(p,c,args):
    if not args.data or not args.entrypoint: raise ValueError('data and entrypoint required')
    source=local_file(p,args.data);code=local_file(p,args.entrypoint)
    if source.suffix.lower() not in ('.csv','.tsv') or code.suffix.lower()!=('.py' if c['engine']=='python' else '.R'): raise ValueError('unsupported data/entrypoint')
    # Use the same parser for preflight as explicit cleaning; no silent coercion.
    from data_quality import load
    if getattr(args,'streaming',False):
        from streaming_profile import profile_stream
        profile_stream(source,distinct_limit=0)
    else:load(source)
    if not code.is_relative_to((p/'src').resolve()): raise ValueError('entrypoint must be inside src')
    source_path=source.relative_to(p).as_posix()
    previous=read(p/'data-sources.json') if (p/'data-sources.json').exists() else {}
    provenance=dict(previous) if previous.get('path')==source_path else {'synthetic':None,'source':'user-bound local snapshot; scientific meaning not certified','previous_binding':previous}
    if getattr(args,'aux',None) is not None:
        from auxiliary_sources import register
        provenance['auxiliary_sources']=register(p,args.aux,getattr(args,'aux_metadata',None))
    if getattr(args,'splits',None):
        from preprocessing_time import bound_split_summary
        split_path=local_file(p,args.splits)
        axis=getattr(args,'split_axis',None);time_column=getattr(args,'time_column',None);as_of_column=getattr(args,'as_of_column',None);entity=getattr(args,'entity',None)
        summary=bound_split_summary(source,split_path,axis,time_column,as_of_column,entity)
        provenance['split_metadata']={'path':args.splits,'sha256':digest(split_path),'axis':axis,'time_column':time_column,'as_of_column':as_of_column,'entity':entity}
    provenance.update(path=source_path,sha256=digest(source),binding='explicit local bind; provenance metadata retained')
    c.update(mode='research',entrypoint=code.relative_to(p).as_posix(),output_contract='regression-v1')
    write(p/'data-sources.json',provenance);write(p/'experiment.json',c)
    return {'status':'bound','id':c['id'],'mode':'research','production_ready':False}

def validate_research_outputs(out):
    m=read(output_file(out,'metrics.json'))
    if not {'n_train','n_test','rmse'} <= set(m): raise ValueError('regression metrics required')
    for k,v in m.items():
        if not isinstance(v,(int,float)) or isinstance(v,bool) or not math.isfinite(v): raise ValueError('metrics must be finite numbers')
    if m['rmse']<0 or any(not isinstance(m[k],int) or m[k]<=0 for k in ('n_train','n_test')): raise ValueError('invalid regression counts/error')
    head,rows=output_csv(out,'residuals.csv')
    if head!=['observed','predicted','residual']: raise ValueError('invalid residual schema')
    if len(rows)!=m['n_test']: raise ValueError('residual count mismatch')
    for row in rows:
        y,pred,res=(float(row[k]) for k in ['observed','predicted','residual'])
        if not all(math.isfinite(v) for v in (y,pred,res)) or not math.isclose(y-pred,res,rel_tol=1e-8,abs_tol=1e-7): raise ValueError('residual inconsistency')
    check_rmse(m['rmse'],(float(r['residual']) for r in rows))
    chead,co=output_csv(out,'coefficients.csv')
    if not {'term','estimate'}<=set(chead): raise ValueError('invalid coefficients')
    if not co or len({r['term'] for r in co})!=len(co) or not all(r['term'] and math.isfinite(float(r['estimate'])) for r in co): raise ValueError('invalid coefficient values')
    return m,rows

def run(p,c,args,environment=None):
    if c['mode'] not in ('demo','research'): raise ValueError('unsupported mode')
    if args.timeout<=0: raise ValueError('timeout must be positive')
    exe=runtime(p,c,args)
    if not exe or not doctor(p,c,args)['runtime_available']:
        return {'status':'blocked','reason':'Requested runtime unavailable'}
    env=dict(environment) if environment is not None else env_for(p,c)
    provenance=read(p/'data-sources.json')
    source=local_file(p,provenance['path'])
    if digest(source)!=provenance['sha256']: raise ValueError('source fingerprint mismatch')
    if c['mode']=='demo' and not provenance.get('synthetic'): raise ValueError('demo requires synthetic source')
    split_spec=provenance.get('split_metadata')
    if split_spec and digest(local_file(p,split_spec['path']))!=split_spec['sha256']:raise ValueError('split metadata fingerprint mismatch')
    for auxiliary in provenance.get('auxiliary_sources',[]):
        if digest(local_file(p,auxiliary['path']))!=auxiliary['sha256']:raise ValueError('auxiliary fingerprint mismatch')
    code=local_file(p,c.get('entrypoint','src/'+('pipeline.py' if c['engine']=='python' else 'pipeline.R')))
    rid=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:12]
    out=p/'runs'/rid; out.mkdir(exist_ok=False)
    input_name='input'+source.suffix.lower()
    manifest={'schema_version':1,'experiment_id':c['id'],'run_id':rid,'engine':c['engine'],'status':'running','mode':c['mode'],'started':time.time(),'production_ready':False,'scientific_status':'not_evaluated','status_source':'runner'}
    plan_audit=inspect_plan(p/'analysis-plan.json');manifest.update(plan_declared=plan_audit['plan_declared'],plan_audit=plan_audit)
    write(out/'manifest.json',manifest)
    phase='snapshot'
    try:
        shutil.copyfile(source,out/input_name)
        (out/input_name).chmod(0o444)
        if digest(out/input_name)!=provenance['sha256']: raise ArtifactRefused('input changed during snapshot')
        if c['mode']=='research':
            src=p/'src'
            if src.is_symlink() or any(q.is_symlink() or not (q.is_file() or q.is_dir()) for q in src.rglob('*')): raise ValueError('nonregular source files refused')
            shutil.copytree(src,out/'src',ignore=shutil.ignore_patterns('__pycache__','.venv'))
            executed=out/code.relative_to(p)
        else:
            shutil.copyfile(code,out/code.name);executed=out/code.name
        metadata={}
        for name in ('experiment.json','analysis-plan.json','data-sources.json','pyproject.toml','uv.lock','poetry.lock','Pipfile.lock','requirements.txt','requirements-observed.txt','requirements.lock','renv.lock'):
            if (p/name).exists() or (p/name).is_symlink():
                original=local_file(p,name);snapshot=out/'metadata'/name
                snapshot.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(original,snapshot)
                metadata[name]=digest(snapshot)
        plan_audit=inspect_plan(out/'metadata/analysis-plan.json');manifest.update(plan_declared=plan_audit['plan_declared'],plan_audit=plan_audit)
        if provenance.get('auxiliary_sources'):
            from auxiliary_sources import snapshot
            auxiliary=snapshot(p,provenance['auxiliary_sources'],out/'auxiliary')
            write(out/'aux-inputs.json',{k:v['snapshot_path'] for k,v in auxiliary.items()})
            manifest['auxiliary_sources']={k:{field:v[field] for field in ('path','sha256','snapshot_name','uri','license','version')} for k,v in auxiliary.items()}
            env['SF_AUX']=str(out/'aux-inputs.json')
        if split_spec:
            from preprocessing_time import bound_split_summary
            split_snapshot=out/'metadata'/'split-assignment.csv';shutil.copyfile(local_file(p,split_spec['path']),split_snapshot);metadata['split-assignment.csv']=digest(split_snapshot)
            manifest['split_summary']=bound_split_summary(out/input_name,split_snapshot,split_spec['axis'],split_spec['time_column'],split_spec['as_of_column'],split_spec['entity'])
        env.update(SF_RUN_DIR=str(out),SF_DATA=str(out/input_name),SF_SEED=str(c['seed']))
        cmd=[exe]+(['--vanilla'] if c['engine']=='r' else [])+[str(executed)]
        manifest.update(git=git_state(p),input_sha256=digest(out/input_name),code_sha256=digest(executed),config_sha256=metadata['experiment.json'],metadata_sha256=metadata,seed=c['seed'],runtime=doctor(p,c,args),runtime_executable=exe)
        if c['mode']=='research':
            manifest['source_tree_sha256']={q.relative_to(out/'src').as_posix():digest(q) for q in (out/'src').rglob('*') if q.is_file()}
            manifest['scientific_review']='not certified by output validation'
        write(out/'manifest.json',manifest)
        # Keep bounded private logs; never embed their raw text in shared reports.
        from execution_logs import run_logged
        phase='execute'
        result=run_logged(cmd,cwd=p,env=env,log_dir=out/'private-logs',timeout=args.timeout)
        manifest['exit_code']=result.returncode
        if result.returncode:
            try:
                run_artifacts(out,input_name,executed)
                (validate_outputs(out) if c['mode']=='demo' else validate_research_outputs(out))
                manifest['artifact_diagnostic']={'status':'valid_but_not_accepted','reason':'nonzero exit remains failed'}
            except Exception as diagnostic:
                manifest['artifact_diagnostic']={'status':'invalid','error_type':type(diagnostic).__name__}
            raise SubprocessFailed('nonzero subprocess exit')
        phase='validate'
        if digest(out/input_name)!=provenance['sha256']: raise ArtifactRefused('pipeline modified input snapshot')
        for item in manifest.get('auxiliary_sources',{}).values():
            if digest(out/'auxiliary'/item['snapshot_name'])!=item['sha256']:raise ArtifactRefused('auxiliary snapshot modified')
        run_artifacts(out,input_name,executed)  # Refuse symlinks/nonregular files before opening outputs.
        metrics, rows=(validate_outputs(out) if c['mode']=='demo' else validate_research_outputs(out))
        manifest['status']='succeeded';manifest['metrics']=metrics
        residual_scale=max(.001,max(abs(float(row['residual'])) for row in rows))
        points=''.join('<circle cx="%.2f" cy="%.2f" r="3"/>'%(20+i*450/max(1,len(rows)-1),100-60*float(row['residual'])/residual_scale) for i,row in enumerate(rows))
        report='<!doctype html><meta charset="utf-8"><title>Regression diagnostics</title>'+boundary_html(plan_audit,manifest.get('split_summary'),counts={'train':metrics['n_train'],'test':metrics['n_test']})+'<h1>'+html.escape(c['id'])+'</h1><p>Run '+rid+' · '+('synthetic OLS demo' if c['mode']=='demo' else 'user-bound regression batch')+' · not production validated</p><pre>'+html.escape(json.dumps(metrics,indent=2))+'</pre><h2>Held-out residuals</h2><p>Horizontal: held-out observation index; vertical: residual (target units; see analysis plan), centered at zero. No inferential intervals.</p><svg role="img" aria-label="Held-out residual plot" viewBox="0 0 500 200"><path d="M10 100H490" stroke="gray"/><g fill="#145da0">'+points+'</g></svg>'
        with (out/'report.html').open('x',encoding='utf-8') as f: f.write(report)
        manifest['artifacts']=run_artifacts(out,input_name,executed)
    except Exception as e:
        manifest['status']='failed';manifest['error_type']=type(e).__name__;manifest.update(failure(e,phase))
        # Exception values can include secrets; return a safe generic failure.
        manifest['error']='Pipeline failed or output contract violated; no production promotion'
    finally:
        receipt=out/'private-logs/receipt.json'
        if receipt.is_file(): manifest['execution_receipt_sha256']=digest(receipt)
        if manifest['status']=='failed' and not (out/'report.html').exists() and not (out/'report.html').is_symlink():
            (out/'report.html').write_text('<!doctype html><meta charset="utf-8">'+boundary_html(plan_audit)+'<p>Run failed: '+html.escape(manifest.get('failure_category','unknown'))+'. Private traceback stays in private-logs.</p>',encoding='utf-8')
        manifest['ended']=time.time();write(out/'manifest.json',manifest)
    return {'status':manifest['status'],'run_id':rid,'path':str(out),'plan_declared':manifest['plan_declared'],'scientific_status':manifest['scientific_status'],'warnings':[plan_audit['warning']] if plan_audit.get('warning') else []}

def dashboard(w):
    items=[]
    for ident in sorted(read(w/'registry.json')['experiments']):
        p,c=resolve(w,ident)
        for mf in sorted([*(p/'runs').glob('*/manifest.json'),*(p/'replays').glob('*/runs/*/manifest.json')]):
            m=read(mf); link=(mf.parent/'report.html').relative_to(w).as_posix()
            row=[ident,c['engine'],m.get('mode','demo'),m['run_id'],m['status'],str(m.get('status_source') or 'unrecorded'),str(m.get('plan_declared','unrecorded')),str(m.get('plan_audit',{}).get('context',{}).get('split_axis') or 'not recorded'),str(m.get('metrics',{}).get('rmse','—'))]
            items.append('<tr>'+''.join('<td'+(' style="background:#ffe5b4"' if m.get('status_source')=='manual_override' else '')+'>'+html.escape(x)+'</td>' for x in row)+'<td>'+('<a href="'+html.escape(link,quote=True)+'">Diagnostics</a>' if (mf.parent/'report.html').exists() else 'Unavailable')+'</td></tr>')
    page='<!doctype html><meta charset="utf-8"><title>Experiments</title><style>body{font:16px system-ui;margin:3em;max-width:1100px}td,th{padding:.6em;border-bottom:1px solid #ccc;text-align:left}svg{max-width:100%}</style><h1>Statistical experiments</h1><p>Research batches and synthetic interface demos. Compare metrics only for the same task, data snapshot, split, definition and unit.</p><h2>Default DAG (custom analysis stages may differ)</h2><svg role="img" aria-label="Source to split to fit to evaluate to report" viewBox="0 0 800 60">'
    for i,label in enumerate(['Source','Split','Fit','Evaluate','Report']):
        x=i*160;page+=f'<rect x="{x}" y="5" width="130" height="40" rx="5" fill="#e6f1fc"/><text x="{x+15}" y="30">{label}</text>'
        if i<4: page+=f'<text x="{x+135}" y="30">→</text>'
    page+='</svg><table><tr><th>Experiment</th><th>Engine</th><th>Mode</th><th>Run</th><th>Status</th><th>Status source</th><th>Plan declared</th><th>Split axis</th><th>RMSE (target units)</th><th>Report</th></tr>'+''.join(items)+'</table>'
    (w/'dashboard.html').write_text(page,encoding='utf-8')
    return {'path':str(w/'dashboard.html'),'runs':len(items)}

def main():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '_shared'))
        from skill_cli import setup_stdio
        setup_stdio()
    except ImportError:
        pass
    ap=argparse.ArgumentParser(); ap.add_argument('action',choices=['init','doctor','bind','run','plan','run-pipeline','dashboard','replay']);ap.add_argument('--workspace',type=Path,required=True);ap.add_argument('--id');ap.add_argument('--engine',choices=['python','r'],default='python');ap.add_argument('--python');ap.add_argument('--rscript');ap.add_argument('--timeout',type=float,default=120);ap.add_argument('--data');ap.add_argument('--entrypoint');ap.add_argument('--spec',default='config/pipeline.json');ap.add_argument('--pipeline-example',action='store_true');ap.add_argument('--prediction-example',action='store_true');ap.add_argument('--smoke',action='store_true');ap.add_argument('--streaming',action='store_true');ap.add_argument('--aux',action='append');ap.add_argument('--aux-metadata');ap.add_argument('--run-id');ap.add_argument('--splits');ap.add_argument('--split-axis',choices=['entity','time','both']);ap.add_argument('--time-column');ap.add_argument('--as-of-column');ap.add_argument('--entity')
    a=ap.parse_args();w=a.workspace.resolve()
    try:
        if a.action=='init': result=init(w,a.id,a.engine,a.pipeline_example,a.prediction_example)
        elif a.action=='dashboard': result=dashboard(w)
        else:
            p,c=resolve(w,a.id)
            if a.action=='replay':
                from replay_run import replay
                result=replay(p,c,a)
            elif a.action in ('plan','run-pipeline'):
                from pipeline_engine import load_spec, plan, execute
                specification=load_spec(local_file(p,a.spec))
                result=plan(specification) if a.action=='plan' else execute(p,specification,a,env_for(p,c),c['id'])
            else:
                result=doctor(p,c,a) if a.action=='doctor' else bind(p,c,a) if a.action=='bind' else run(p,c,a)
        print(json.dumps(result,ensure_ascii=False));return 2 if (a.action=='doctor' and a.smoke and result.get('smoke',{}).get('status')!='passed') or result.get('status') in ('failed','blocked') else 0
    except Exception as e:
        print(json.dumps({'status':'error','error_type':type(e).__name__,'message':'Operation failed; check id, paths, registry lock, source fingerprint and configuration.'}));return 2
if __name__=='__main__': raise SystemExit(main())
