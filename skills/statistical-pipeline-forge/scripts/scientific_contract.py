"""Versioned scientific result declarations; never a statistical certification."""
import math

FAMILIES = {'regression', 'binary_classification', 'resampling_inference', 'unsupervised'}

def text(value):
    return isinstance(value, str) and bool(value.strip()) and not value.strip().upper().startswith(('REPLACE', 'TODO', 'TBD'))

def require(condition, message):
    if not condition:
        raise ValueError(message)

def validate(value):
    require(isinstance(value, dict), 'scientific result must be an object')
    fields = {'schema_version', 'task_family', 'estimand', 'target', 'units', 'validation', 'features', 'metrics', 'uncertainty', 'limitations'}
    require(set(value) == fields, 'scientific result fields differ from v1')
    require(type(value['schema_version']) is int and value['schema_version'] == 1, 'unsupported scientific version')
    family = value['task_family']
    require(isinstance(family,str) and family in FAMILIES, 'unknown scientific task family')
    for key in ('estimand', 'units', 'uncertainty'):
        require(text(value[key]), key + ' must be declared')
    require((value['target'] is None if family == 'unsupervised' else text(value['target'])), 'target incompatible with task family')
    require(isinstance(value['limitations'],list) and bool(value['limitations']) and all(text(x) for x in value['limitations']), 'limitations required')
    v = value['validation']
    require(isinstance(v,dict) and set(v) == {'scheme','independent_unit','aggregation','weighting','n','selection_scope'}, 'validation fields differ from v1')
    for key in ('scheme','independent_unit','weighting','selection_scope'):
        require(text(v[key]), 'validation ' + key + ' required')
    require(v['aggregation'] in ('pooled','mean_fold','single_estimate'), 'unknown metric aggregation')
    require(type(v['n']) is int and v['n'] > 0, 'positive evaluation n required')
    features=value['features']
    require(isinstance(features,list), 'actual fitted features must be listed')
    names=[]
    for f in features:
        require(isinstance(f,dict) and set(f)=={'name','role','availability','fit_scope'}, 'feature fields differ from v1')
        require(all(text(f[k]) for k in f), 'feature declarations incomplete')
        require(f['role'] in ('predictor','id','time'), 'outcome or post-outcome cannot be fitted predictors')
        names.append(f['name'])
    require(len(set(names))==len(names), 'duplicate fitted features')
    require(value['target'] not in names, 'target included among fitted features')
    metrics=value['metrics']
    require(isinstance(metrics,list) and bool(metrics), 'metrics required')
    flags=[]; metric_names=[]
    for m in metrics:
        require(isinstance(m,dict) and set(m)=={'name','value','baseline','direction','unit','threshold_policy'}, 'metric fields differ from v1')
        require(all(text(m[k]) for k in ('name','unit','threshold_policy')), 'metric semantics required')
        require(m['direction'] in ('minimize','maximize','descriptive'), 'unknown metric direction')
        for key in ('value','baseline'):
            require((key=='baseline' and m[key] is None and family in ('unsupervised','resampling_inference')) or (type(m[key]) in (int,float) and math.isfinite(m[key])), 'finite metric/baseline required')
        name=m['name']; metric_names.append(name)
        if name in ('rmse','mae','log_loss','brier'):
            require(m['direction']=='minimize', 'loss must be minimized')
        if name in ('auc','average_precision','accuracy'):
            require(m['direction']=='maximize', 'discrimination/accuracy must be maximized')
        if name in ('auc','average_precision','accuracy','brier'):
            require(0<=m['value']<=1 and (m['baseline'] is None or 0<=m['baseline']<=1), 'bounded metric outside [0,1]')
        if name in ('rmse','mae','log_loss','brier'):
            require(m['value']>=0 and (m['baseline'] is None or m['baseline']>=0), 'negative loss')
        if m['baseline'] is not None and m['direction'] != 'descriptive':
            better=m['value'] < m['baseline'] if m['direction']=='minimize' else m['value'] > m['baseline']
            if not better: flags.append('baseline_not_improved:'+name)
    require(len(set(metric_names))==len(metric_names), 'duplicate metric names')
    if family=='binary_classification':
        require(bool(set(metric_names)&{'log_loss','brier'}), 'binary classification requires a proper probability score; RMSE alone is insufficient')
    if v['n']<30: flags.append('small_evaluation_sample_review_uncertainty')
    return {'declaration_status':'checked', 'scientific_validity':'not_certified', 'task_family':family, 'estimand':value['estimand'], 'aggregation':v['aggregation'], 'validation':v, 'metrics':metrics, 'uncertainty':value['uncertainty'], 'limitations':value['limitations'], 'flags':flags}
