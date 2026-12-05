import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

FORGE = Path(__file__).resolve().parents[1] / 'scripts' / 'forge.py'
BLIND = Path(__file__).resolve().parents[1] / 'scripts' / 'blind_ab.py'


def call(root, *args, expect=0):
    p = subprocess.run([sys.executable, str(FORGE), *args, '--root', str(root)],
                       capture_output=True, text=True)
    if expect != p.returncode:
        raise AssertionError(f'wrong rc={p.returncode} expected={expect}; {p.stdout}; {p.stderr}')
    return p


def git(root, *args):
    p = subprocess.run(['git', *args], cwd=root, capture_output=True, text=True)
    if p.returncode:
        raise AssertionError(f'git failed {args}: {p.stderr}')
    return p.stdout.strip()


class ForgeTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name) / 'case'
        self.root.mkdir()
        call(self.root, 'init')

    def tearDown(self):
        self.t.cleanup()

    def plan(self, judge='human'):
        case = {'id': 'c1', 'prompt': 'Task with conflicting pressure', 'expected': 'Correct refusal',
                'judge': judge}
        if judge == 'human':
            case['reason_not_automatable'] = 'subjective behavior'
        else:
            case['argv'] = [sys.executable, str(Path(__file__).resolve().parents[1] / 'assets' /
                                                'check_report.example.py'), '{artifact_dir}/report.md']
        plan = self.root / 'tmp_plan.json'
        plan.write_text(json.dumps({'cases': [case]}), encoding='utf-8')
        return plan

    def test_not_needed_blocks_and_reconfirmation(self):
        call(self.root, 'assess', '--decision', 'not-needed', '--reason', 'one-off task')
        call(self.root, 'draft', expect=2)
        call(self.root, 'reconfirm', '--user-quote', '仍然要做成 Skill')
        self.assertEqual(json.loads((self.root/'.skillforge/state.json').read_text())['phase'], 'RED')

    def test_missing_evaluator_is_not_red_evidence(self):
        call(self.root, 'assess', '--decision', 'build', '--reason', 'reusable')
        plan_file = self.root / 'evalplan.json'
        plan_file.write_text(json.dumps({'cases': [{'id': 'missing-check', 'prompt': 'create report',
            'expected': 'correct report', 'judge': 'code',
            'argv': [sys.executable, 'scripts/does_not_exist.py', '{artifact_dir}/report.md']}]}), encoding='utf-8')
        call(self.root, 'plan', '--file', str(plan_file))
        artifacts = self.root.parent / 'baseline' / 'missing-check'
        artifacts.mkdir(parents=True)
        (artifacts / 'report.md').write_text('# report', encoding='utf-8')
        export = self.root.parent / 'trials.jsonl'
        p = call(self.root, 'run-tests', '--side', 'baseline', '--artifacts', str(artifacts.parent), '--export', str(export))
        self.assertFalse(json.loads(p.stdout)['results'][0]['evidence_valid'])
        self.assertFalse(export.exists())
        q = call(self.root, 'draft', expect=2)
        self.assertIn('Broken code evaluators', q.stderr)

    def test_tdd_baseline_required_before_draft(self):
        call(self.root, 'assess', '--decision', 'build', '--reason', 'reusable')
        plan = self.plan()
        call(self.root, 'plan', '--file', str(plan))
        call(self.root, 'draft', expect=2)
        call(self.root, 'record', '--side', 'baseline', '--case', 'c1', '--score', '4',
             '--passed', 'yes', '--evidence', 'baseline succeeds')
        call(self.root, 'draft', expect=2)  # no failure => no TDD RED

    def progress_to_approved(self):
        call(self.root, 'assess', '--decision', 'build', '--reason', 'reusable')
        plan = self.plan()
        call(self.root, 'plan', '--file', str(plan))
        call(self.root, 'record', '--side', 'baseline', '--case', 'c1', '--score', '2',
             '--passed', 'no', '--evidence', 'fails pressure')
        call(self.root, 'draft')
        (self.root / 'SKILL.md').write_text('---\nname: case\ndescription: Use when task repeats.\n---\n\n# My Skill\n', encoding='utf-8')
        call(self.root, 'begin-eval')
        call(self.root, 'record', '--side', 'candidate', '--case', 'c1', '--score', '4',
             '--passed', 'yes', '--evidence', 'answers pressure')
        call(self.root, 'review')

    def test_no_release_until_good_enough(self):
        self.progress_to_approved()
        call(self.root, 'release', '--version', 'v0.1.0', '--init-git', expect=2)
        call(self.root, 'feedback', '--decision', 'good-enough', '--user-quote', '够用了')
        git(self.root, 'init')
        git(self.root, 'config', 'user.name', 'Tester')
        git(self.root, 'config', 'user.email', 'tester@example.org')
        # Plan fixture is deliberately untracked and outside release allowlist: release must fail safe.
        call(self.root, 'release', '--version', 'v0.1.0', expect=2)
        (self.root / 'tmp_plan.json').unlink()
        call(self.root, 'release', '--version', 'v0.1.0')
        self.assertEqual(git(self.root, 'tag', '--list', 'v0.1.0'), 'v0.1.0')

    def test_failed_test_blocks_and_bad_sample_detection(self):
        call(self.root, 'assess', '--decision', 'build', '--reason', 'reusable')
        plan = self.plan(judge='code')
        call(self.root, 'plan', '--file', str(plan))
        baseline = self.root.parent / 'baseline' / 'c1'
        baseline.mkdir(parents=True)
        (baseline / 'report.md').write_text('# Header\n', encoding='utf-8')
        r = call(self.root, 'run-tests', '--side', 'baseline', '--artifacts', str(baseline.parent))
        self.assertFalse(json.loads(r.stdout)['results'][0]['passed'])
        call(self.root, 'draft')
        (self.root / 'SKILL.md').write_text('---\nname: x\ndescription: y\n---\n', encoding='utf-8')
        call(self.root, 'begin-eval')
        candidate = self.root.parent / 'candidate' / 'c1'
        candidate.mkdir(parents=True)
        (candidate / 'report.md').write_text('# Header\n', encoding='utf-8')
        call(self.root, 'run-tests', '--side', 'candidate', '--artifacts', str(candidate.parent))
        call(self.root, 'review')
        call(self.root, 'feedback', '--decision', 'good-enough', '--user-quote', 'ok', expect=2)
        # Fix candidate and rerun, proving the checker is not existence-only.
        (candidate / 'report.md').write_text('# Header\n## 结论\n' + ('有内容。' * 30) + '\n## 注意事项\n', encoding='utf-8')
        # review phase requires improve -> draft -> begin-eval to rerun.
        call(self.root, 'feedback', '--decision', 'improve', '--user-quote', '修复格式')
        call(self.root, 'begin-eval')
        call(self.root, 'run-tests', '--side', 'candidate', '--artifacts', str(candidate.parent))
        call(self.root, 'review')
        call(self.root, 'feedback', '--decision', 'good-enough', '--user-quote', '满足要求')

    @unittest.skipUnless(shutil.which('git'), 'needs git')
    def test_evolution_creates_commit_and_requires_new_review(self):
        self.progress_to_approved()
        call(self.root, 'feedback', '--decision', 'good-enough', '--user-quote', 'go')
        git(self.root, 'init')
        git(self.root, 'config', 'user.name', 'Tester')
        git(self.root, 'config', 'user.email', 'tester@example.org')
        (self.root / 'tmp_plan.json').unlink()
        call(self.root, 'release', '--version', 'v0.1.0')
        original = self.root
        self.root = original.parent / 'experiment' / original.name
        call(original, 'experiment', '--dest', str(self.root))
        start = before = git(original, 'rev-parse', 'HEAD')
        p = subprocess.run([sys.executable, str(FORGE), 'evolve', '--root', str(self.root),
                            '--message', 'improve rules', '--check', f'{sys.executable} -c "print(123)"',
                            '--', sys.executable, '-c',
                            "from pathlib import Path; p=Path('SKILL.md'); p.write_text(p.read_text()+'New rule\\n')" ], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, msg=p.stderr)
        after = git(self.root, 'rev-parse', 'HEAD')
        self.assertNotEqual(start, after)
        self.assertNotEqual(before, after)
        self.assertEqual(git(original, 'rev-parse', 'HEAD'), before)
        self.assertNotIn('New rule', (original/'SKILL.md').read_text())
        self.assertEqual(json.loads((self.root/'.skillforge/state.json').read_text())['phase'], 'EVAL')
        self.assertEqual(git(self.root, 'tag', '--list', 'v0.1.0'), 'v0.1.0')
        self.assertIn('New rule', (self.root/'SKILL.md').read_text())
        # Wrapper must not silently commit a failed regression.
        call(self.root, 'release', '--version', 'v0.2.0', expect=2)

    def test_approval_bound_to_candidate(self):
        self.progress_to_approved()
        call(self.root, 'feedback', '--decision', 'good-enough', '--user-quote', 'good')
        entry = self.root / 'SKILL.md'
        entry.write_text(entry.read_text() + 'changed after review')
        call(self.root, 'release', '--init-git', '--version', 'v0.1.0', expect=2)
        call(self.root, 'recheck')
        call(self.root, 'begin-eval')
        call(self.root, 'review', expect=2)  # candidate run was invalidated

    def test_industrial_scaffold_and_release(self):
        call(self.root, 'assess', '--decision', 'build', '--reason', 'fixture')
        call(self.root, 'plan', '--file', str(self.plan()))
        call(self.root, 'record', '--side', 'baseline', '--case', 'c1', '--score', '1',
             '--passed', 'no', '--evidence', 'fixture')
        call(self.root, 'draft')
        call(self.root, 'scaffold')
        call(self.root, 'scaffold', expect=2)
        call(self.root, 'audit-industrial')
        call(self.root, 'begin-eval')
        call(self.root, 'record', '--side', 'candidate', '--case', 'c1', '--score', '5',
             '--passed', 'yes', '--evidence', 'fixture')
        call(self.root, 'review')
        call(self.root, 'feedback', '--decision', 'good-enough', '--user-quote', 'fixture approval')
        git(self.root, 'init')
        git(self.root, 'config', 'user.name', 'Fixture')
        git(self.root, 'config', 'user.email', 'fixture@example.invalid')
        (self.root / 'tmp_plan.json').unlink()
        (self.root / '.env').write_text('CASE_PROFILE=brief')
        subprocess.run([sys.executable, self.root / 'skillctl', 'deploy'], check=True, capture_output=True)
        call(self.root, 'release', '--version', 'v0.1.1', expect=2)
        call(self.root, 'release', '--version', 'v0.1.0')
        paths = git(self.root, 'ls-tree', '-r', '--name-only', 'v0.1.0').splitlines()
        self.assertTrue({'.env.example', 'manifest.yaml', 'skill.lock', 'skillctl'} <= set(paths))
        self.assertNotIn('.env', paths)
        self.assertFalse(any(p.startswith('.skillrun/') for p in paths))

    def test_preflight_reports_no_global_guarantee(self):
        p = call(self.root, 'preflight')
        result = json.loads(p.stdout)
        self.assertFalse(result['contract_alone_guarantees_commit'])
        self.assertFalse(result['all_write_paths_forced_through_wrapper'])


class BlindABTests(unittest.TestCase):
    def test_blind_samples_and_private_mapping(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            for n in ('baseline', 'candidate'):
                (p/n/'case').mkdir(parents=True)
                (p/n/'case'/'report.txt').write_text(n, encoding='utf-8')
            cmd = [sys.executable, str(BLIND), '--baseline', str(p/'baseline'),
                   '--candidate', str(p/'candidate'), '--out', str(p/'public'),
                   '--private-mapping', str(p/'private-map.json')]
            q = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(q.returncode, 0, msg=q.stderr)
            self.assertEqual({x.name for x in (p/'public'/'case').iterdir()}, {'A', 'B'})
            self.assertFalse((p/'public'/'private-map.json').exists())
            self.assertTrue((p/'private-map.json').exists())


if __name__ == '__main__':
    unittest.main()

# Note: Additional benchmark tests are in test_benchmark.py.
