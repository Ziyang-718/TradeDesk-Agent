import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from scientific_contract import validate
from pipeline_contracts import validate_product
from pipeline_engine import probe_descriptor_access


def result():
    return dict(schema_version=1,task_family='binary_classification',estimand='Probability in held-out patients',target='disease',units='probability',validation=dict(scheme='grouped CV',independent_unit='patient',aggregation='mean_fold',weighting='equal patients',n=25,selection_scope='inner folds only'),features=[dict(name='age',role='predictor',availability='before diagnosis',fit_scope='training fold only')],metrics=[dict(name='log_loss',value=.7,baseline=.6,direction='minimize',unit='nats per patient',threshold_policy='not applicable')],uncertainty='conditional bootstrap; excludes model selection uncertainty',limitations=['No external hospital validation'])

class ScientificTests(unittest.TestCase):
    def test_negative_result_accepted_and_flagged(self):
        r=validate(result())
        self.assertIn('baseline_not_improved:log_loss',r['flags'])
        self.assertEqual(r['scientific_validity'],'not_certified')
    def test_classification_needs_no_regression_artifacts(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d,'result.json').write_text(json.dumps(result()))
            meta=validate_product(Path(d),'result.json',{'type':'scientific-v1'})
            self.assertEqual(meta['scientific_declaration']['task_family'],'binary_classification')
    def test_reject_bad_scientific_cases(self):
        for mutate in (lambda r:r['features'][0].update(role='post_outcome'), lambda r:r.update(estimand='REPLACE'),lambda r:r['validation'].update(n=True),lambda r:r['metrics'][0].update(name='rmse'),lambda r:r['features'][0].update(name='disease'),lambda r:r['metrics'][0].update(baseline=None),lambda r:r['validation'].update(aggregation='weighted_auc_magic')):
            r=result();mutate(r)
            with self.assertRaises(ValueError):validate(r)
    def test_bounded_probability(self):
        r=result();r['metrics'].append(dict(r['metrics'][0],name='auc',value=1.1))
        with self.assertRaises(ValueError):validate(r)
    def test_unsupervised_has_no_fabricated_target(self):
        r=result();r.update(task_family='unsupervised',target=None);r['metrics']=[dict(r['metrics'][0],name='stability_ari',baseline=None,direction='descriptive')]
        self.assertEqual(validate(r)['task_family'],'unsupervised')
    def test_wrapped_os_open_capability(self):
        original=os.open
        def wrapper(*a,**kw):return original(*a,**kw)
        with patch('os.open',wrapper):probe_descriptor_access()
    def test_os_error_preserved(self):
        original=os.open
        def denied(path,*args,**kwargs):
            if path=='.':raise PermissionError(13,'probe denied')
            return original(path,*args,**kwargs)
        with patch('os.open',side_effect=denied):
            with self.assertRaises(PermissionError):probe_descriptor_access()

class EndToEndTests(unittest.TestCase):
    def test_dag_reports_and_verifies_classification_declaration(self):
        from types import SimpleNamespace
        from pipeline_engine import execute
        from run_evidence import verify_run
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'src').mkdir()
            payload=json.dumps(result())
            (root/'src/run.py').write_text("import os,pathlib\npathlib.Path(os.environ['SF_RUN_DIR'],'result.json').write_text("+repr(payload)+")\n")
            spec={'schema_version':1,'id':'classification','stages':[{'id':'evaluate','engine':'python','entrypoint':'src/run.py','products':{'result':{'path':'result.json','contract':{'type':'scientific-v1'}}}}]}
            run=execute(root,spec,SimpleNamespace(python=sys.executable,rscript=None),{},'case')
            self.assertEqual(run['status'],'succeeded', (Path(run['path'])/'manifest.json').read_text())
            out=Path(run['path']);manifest=json.loads((out/'manifest.json').read_text())
            self.assertEqual(manifest['scientific_status'],'not_evaluated')
            self.assertIn('baseline_not_improved:log_loss',(out/'report.html').read_text())
            self.assertEqual(manifest['scientific_declarations'][0]['aggregation'],'mean_fold')
            self.assertEqual(verify_run(out)['status'],'verified')
