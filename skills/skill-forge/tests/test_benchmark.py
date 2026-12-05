import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'benchmark.py'


class BenchmarkTests(unittest.TestCase):
    def test_genuine_observation_statistics(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'trials.jsonl'
            observations = [
                {'case': 'x', 'side': 'baseline', 'passed': False, 'duration_seconds': 2, 'tokens': 100},
                {'case': 'x', 'side': 'baseline', 'passed': True, 'duration_seconds': 4, 'tokens': 120},
                {'case': 'x', 'side': 'candidate', 'passed': True, 'duration_seconds': 1, 'tokens': 80},
                {'case': 'x', 'side': 'candidate', 'passed': True, 'duration_seconds': 3, 'evaluator_seconds': 0.25, 'tokens': 90}
            ]
            path.write_text(''.join(json.dumps(x) + '\n' for x in observations), encoding='utf-8')
            p = subprocess.run([sys.executable, str(SCRIPT), '--input', str(path), '--min-trials', '2'],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            data = json.loads(p.stdout)['cases'][0]
            self.assertEqual(data['pass_rate_delta_pp'], 50.0)
            self.assertEqual(data['candidate']['mean_duration_seconds'], 2)
            self.assertEqual(data['baseline']['n'], 2)
            self.assertEqual(data['candidate']['mean_evaluator_seconds'], 0.25)
            self.assertIsNone(data['baseline']['mean_evaluator_seconds'])

    def test_invalid_boolean_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'bad.jsonl'
            path.write_text(json.dumps({'case': 'x', 'side': 'candidate', 'passed': 'yes'}) + '\n')
            p = subprocess.run([sys.executable, str(SCRIPT), '--input', str(path)],
                               capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
