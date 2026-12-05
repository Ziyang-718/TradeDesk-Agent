import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

FORGE = Path(__file__).resolve().parents[1] / 'scripts' / 'forge.py'


def command(*args, good=True, env=None):
    p = subprocess.run([sys.executable, *map(str, args)], text=True, capture_output=True, env=env)
    if good and p.returncode:
        raise AssertionError(p.stderr)
    if not good and p.returncode == 0:
        raise AssertionError(p.stdout)
    return json.loads(p.stdout if good else p.stderr)


class IndustrialTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / 'source/case-catalog'
        command(FORGE, 'example', '--root', self.root)
        self.ctl = self.root / 'skillctl'

    def test_dry_run_replay_and_lookup(self):
        command(self.ctl, 'discover')
        command(self.ctl, 'doctor')
        command(self.ctl, 'init', '--dry-run')
        command(self.ctl, 'deploy', '--dry-run')
        self.assertFalse((self.root / '.skillrun').exists())
        first = command(self.ctl, 'deploy', '--auto')
        state = self.root / '.skillrun/state.json'
        stamp = state.stat().st_mtime_ns
        self.assertFalse(command(self.ctl, 'deploy')['changed'])
        self.assertEqual(state.stat().st_mtime_ns, stamp)
        self.assertEqual(command(self.ctl, 'validate')['revision'], first['revision'])
        self.assertEqual(command(self.ctl, 'lookup', 'ASCEND-001')['status'], 'observed')
        command(self.ctl, 'lookup', 'MISSING', good=False)

    def test_profile_priority_and_rollback(self):
        (self.root / '.env').write_text('CASE_PROFILE=brief\n')
        env = dict(os.environ, CASE_PROFILE='full')
        first = command(self.ctl, 'deploy', env=env)
        self.assertEqual(first['profile'], 'full')
        command(self.ctl, 'deploy', '--profile', 'brief', env=env)
        self.assertEqual(set(command(self.ctl, 'lookup', 'ASCEND-001')), {'id', 'status'})
        self.assertEqual(command(self.ctl, 'rollback')['revision'], first['revision'])
        command(self.ctl, 'rollback', good=False)
        self.assertEqual(command(self.ctl, 'doctor', env={})['profile'], 'brief')

    def test_concurrent_deploy(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _: command(self.ctl, 'deploy'), range(5)))
        self.assertEqual(sum(item['changed'] for item in results), 1)

    def test_move_identical_package_and_reject_foreign_bundle(self):
        second = self.base / 'dest/case-catalog'
        command(FORGE, 'example', '--root', second)
        revision = command(self.ctl, 'deploy', '--profile', 'brief')['revision']
        bundle = self.base / 'transfer.json'
        (self.root / '.env').write_text('PRIVATE_TOKEN=example-only\n')
        command(self.ctl, 'export', '--output', bundle)
        doc = json.loads(bundle.read_bytes())
        self.assertEqual(set(doc), {'format', 'name', 'version', 'profile', 'deployment_sha256'})
        self.assertFalse((second / '.skillrun').exists())
        command(second / 'skillctl', 'import', bundle, '--dry-run')
        self.assertFalse((second / '.skillrun').exists())
        self.assertEqual(command(second / 'skillctl', 'import', bundle)['revision'], revision)
        self.assertFalse(command(second / 'skillctl', 'import', bundle)['changed'])
        self.assertEqual(command(second / 'skillctl', 'lookup', 'ASCEND-001'),
                         command(self.ctl, 'lookup', 'ASCEND-001'))
        for key, value in [('version', '8.0.1'), ('format', True), ('deployment_sha256', '0'*64), ('extra', 'x')]:
            bundle.write_text(json.dumps({**doc, key: value}))
            command(second / 'skillctl', 'import', bundle, good=False)
            self.assertEqual(command(second / 'skillctl', 'validate')['revision'], revision)

    def test_failed_deploy_preserves_live_snapshot(self):
        first = command(self.ctl, 'deploy')
        (self.root / 'assets/catalog.json').write_text('[]')
        command(self.ctl, 'deploy', good=False)
        command(FORGE, 'audit-industrial', '--root', self.root, good=False)
        self.assertEqual(command(self.ctl, 'validate')['revision'], first['revision'])

    def test_runtime_rejects_corruption(self):
        command(self.ctl, 'deploy')
        state = self.root / '.skillrun/state.json'
        data = json.loads(state.read_bytes())
        data['current']['data']['cases'][0]['summary'] = 'modified'
        state.write_text(json.dumps(data))
        command(self.ctl, 'validate', good=False)

    def test_inventory_requires_external_bytes(self):
        store = self.base / 'bundle'
        store.mkdir()
        artifact = store / 'wheel.whl'
        artifact.write_bytes(b'synthetic integrity fixture')
        manifest = self.root / 'manifest.yaml'
        meta = json.loads(manifest.read_bytes())
        meta['dependencies'] = [{'name': 'demo', 'kind': 'wheel'}]
        manifest.write_text(json.dumps(meta))
        lock = self.root / 'skill.lock'
        meta = json.loads(lock.read_bytes())
        meta['dependencies'] = [{'name': 'demo', 'version': '1.0.0', 'file': 'wheel.whl',
                                 'sha256': hashlib.sha256(artifact.read_bytes()).hexdigest()}]
        lock.write_text(json.dumps(meta))
        cmd = (FORGE, 'audit-industrial', '--root', self.root)
        command(*cmd, good=False)
        self.assertEqual(command(*cmd, '--artifacts', store)['offline_artifacts'], 1)
        artifact.write_bytes(b'drift')
        command(*cmd, '--artifacts', store, good=False)

    def test_example_no_overwrite(self):
        command(FORGE, 'example', '--root', self.root, good=False)
        self.assertEqual(command(FORGE, 'audit-industrial', '--root', self.root)['locked_files'], 3)
