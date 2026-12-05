import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from scorecard import summarize, VETOES, WEIGHTS


class ScoreTests(unittest.TestCase):
    def test_measured_score_and_veto(self):
        data = {'metrics': {k: {'passed': 1, 'total': 2, 'evidence': 'fixture'} for k in WEIGHTS},
                'gates': {k: {'passed': True, 'evidence': 'fixture'} for k in VETOES}}
        self.assertEqual(summarize(data)['score'], 50)
        data['gates']['integrity']['passed'] = False
        self.assertEqual(summarize(data)['status'], 'blocked')
        self.assertIsNone(summarize(data)['score'])

    def test_missing_observations(self):
        self.assertEqual(summarize({'metrics': {}, 'gates': {}})['status'], 'incomplete')
