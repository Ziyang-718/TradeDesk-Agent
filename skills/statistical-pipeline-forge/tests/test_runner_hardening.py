"""Regression checks for auditable setup and bounded run-local artifacts."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

SCRIPT=Path(__file__).resolve().parents[1]/'scripts/statforge.py'
spec=importlib.util.spec_from_file_location('sf_hardened',SCRIPT)
sf=importlib.util.module_from_spec(spec);spec.loader.exec_module(sf)
sys.path.insert(0,str(SCRIPT.parent))

class RunnerHardening(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.w=Path(self.tmp.name)/'workspace'
        sf.init(self.w,'study','python')
        self.p,self.c=sf.resolve(self.w,'study')
        self.args=SimpleNamespace(timeout=10,python=None,rscript=None)

    def tearDown(self):
        self.tmp.cleanup()

    def execute(self):
        return sf.run(self.p,self.c,self.args)

    def research(self):
        args=SimpleNamespace(data='data/raw/demo.csv',entrypoint='src/pipeline.py')
        sf.bind(self.p,self.c,args)

    def append_pipeline(self,text):
        code=self.p/'src/pipeline.py'
        code.write_text(code.read_text()+'\n'+text+'\n')

    def failed_manifest(self,result):
        self.assertEqual(result['status'],'failed')
        manifest=json.loads((Path(result['path'])/'manifest.json').read_text())
        self.assertEqual(manifest['status'],'failed')
        self.assertIn('ended',manifest)
        return manifest

    def test_snapshot_failure_retains_manifest(self):
        self.research()
        (self.p/'src/link.py').symlink_to(self.p/'src/pipeline.py')
        self.failed_manifest(self.execute())

    def test_copy_failure_retains_manifest(self):
        with mock.patch.object(sf.shutil,'copyfile',side_effect=OSError('private snapshot failure')):
            result=self.execute()
        manifest=self.failed_manifest(result)
        self.assertNotIn('private snapshot failure',json.dumps(manifest))

    def test_copied_input_must_match_bound_fingerprint(self):
        original=sf.shutil.copyfile
        def changed_copy(source,destination,*args,**kwargs):
            result=original(source,destination,*args,**kwargs)
            if Path(destination).name=='input.csv':
                with Path(destination).open('a') as f:f.write('0,999\n')
            return result
        with mock.patch.object(sf.shutil,'copyfile',side_effect=changed_copy):
            result=self.execute()
        self.failed_manifest(result)
        self.assertFalse((Path(result['path'])/'metrics.json').exists())

    def test_pipeline_cannot_change_input_snapshot_unnoticed(self):
        self.append_pipeline("q=__import__('pathlib').Path(os.environ['SF_DATA'])\nq.chmod(0o644)\nq.write_text('x,y\\n0,999\\n')")
        self.failed_manifest(self.execute())

    def test_symlink_metrics_refused(self):
        self.append_pipeline("saved=p.parent/'outside-metrics.json'\n(p/'metrics.json').rename(saved)\n(p/'metrics.json').symlink_to(saved)")
        self.failed_manifest(self.execute())

    def test_report_symlink_does_not_overwrite_target(self):
        target=self.p/'outside-report.txt';target.write_text('keep this value')
        self.append_pipeline("(p/'report.html').symlink_to(p.parent.parent/'outside-report.txt')")
        self.failed_manifest(self.execute())
        self.assertEqual(target.read_text(),'keep this value')

    def test_preexisting_report_is_not_overwritten(self):
        self.append_pipeline("(p/'report.html').write_text('pipeline-owned report')")
        result=self.execute();self.failed_manifest(result)
        self.assertEqual((Path(result['path'])/'report.html').read_text(),'pipeline-owned report')

    @unittest.skipUnless(hasattr(os,'mkfifo'),'requires FIFO support')
    def test_nonregular_extra_artifact_refused_without_opening(self):
        self.append_pipeline("os.mkfifo(p/'unreadable-pipe')")
        self.failed_manifest(self.execute())

    def test_ragged_residual_rejected_in_both_modes(self):
        original=(self.p/'src/pipeline.py').read_text()
        for research in (False,True):
            (self.p/'src/pipeline.py').write_text(original)
            if research:self.research()
            self.append_pipeline("q=p/'residuals.csv'\nlines=q.read_text().splitlines()\nlines[1]+=',unreported'\nq.write_text('\\n'.join(lines)+'\\n')")
            self.failed_manifest(self.execute())

    def test_ragged_coefficients_rejected_in_both_modes(self):
        original=(self.p/'src/pipeline.py').read_text()
        for research in (False,True):
            (self.p/'src/pipeline.py').write_text(original)
            if research:self.research()
            self.append_pipeline("q=p/'coefficients.csv'\nlines=q.read_text().splitlines()\nlines[1]+=',unreported'\nq.write_text('\\n'.join(lines)+'\\n')")
            self.failed_manifest(self.execute())

    def test_extra_outputs_hashed_and_metadata_snapshotted(self):
        (self.p/'uv.lock').write_text('version = 1\n')
        self.research()
        self.append_pipeline("(p/'plots').mkdir()\n(p/'plots'/'diagnostic.txt').write_text('diagnostic artifact')")
        result=self.execute();self.assertEqual(result['status'],'succeeded')
        out=Path(result['path']);manifest=json.loads((out/'manifest.json').read_text())
        self.assertEqual(manifest['artifacts']['plots/diagnostic.txt'],sf.digest(out/'plots/diagnostic.txt'))
        self.assertIn('analysis-plan.json',manifest['metadata_sha256'])
        self.assertIn('data-sources.json',manifest['metadata_sha256'])
        self.assertEqual(manifest['metadata_sha256']['uv.lock'],sf.digest(out/'metadata/uv.lock'))
        self.assertEqual(manifest['config_sha256'],sf.digest(out/'metadata/experiment.json'))
        self.assertFalse(any(name.startswith('metadata/') for name in manifest['artifacts']))

    def test_unchanged_demo_keeps_four_artifacts(self):
        result=self.execute();self.assertEqual(result['status'],'succeeded')
        manifest=json.loads((Path(result['path'])/'manifest.json').read_text())
        self.assertEqual(set(manifest['artifacts']),{'metrics.json','residuals.csv','coefficients.csv','report.html'})

if __name__=='__main__':unittest.main()
