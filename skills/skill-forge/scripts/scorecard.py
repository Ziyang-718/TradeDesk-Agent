#!/usr/bin/env python3
"""Summarize observed deployment trials. Missing evidence leaves the score open."""
import argparse
import json
from pathlib import Path
import sys

WEIGHTS = {'deploy': 25, 'compatibility': 20, 'correctness': 20, 'recovery': 10,
           'replay': 10, 'efficiency': 10, 'maintainability': 5}
VETOES = {'security', 'integrity', 'critical_regression'}


def summarize(data):
    metrics = data['metrics']
    gates = data['gates']
    if set(metrics) - WEIGHTS.keys() or set(gates) - VETOES:
        raise ValueError('unknown metric or veto gate')
    missing = []
    contributions = {}
    for name, weight in WEIGHTS.items():
        item = metrics.get(name)
        if item is None:
            missing.append(name)
            continue
        passed, total = item['passed'], item['total']
        if type(passed) is not int or type(total) is not int or not 0 <= passed <= total or total < 1:
            raise ValueError(f'invalid observation counts: {name}')
        if not isinstance(item['evidence'], str) or not item['evidence'].strip():
            raise ValueError(f'missing evidence reference: {name}')
        contributions[name] = weight * passed / total
    failed = []
    for name in sorted(VETOES):
        gate = gates.get(name)
        if gate is None:
            missing.append(name)
        elif type(gate['passed']) is not bool or not isinstance(gate['evidence'], str) or not gate['evidence'].strip():
            raise ValueError(f'invalid veto evidence: {name}')
        elif not gate['passed']:
            failed.append(name)
    status = 'blocked' if failed else 'incomplete' if missing else 'scored'
    return {'status': status, 'score': round(sum(contributions.values()), 2) if status == 'scored' else None,
            'contributions': contributions, 'missing': missing, 'failed_gates': failed}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('observations', type=Path)
    args = parser.parse_args()
    try:
        result = summarize(json.loads(args.observations.read_bytes()))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0 if result['status'] == 'scored' else 1)
    except (KeyError, ValueError, OSError, TypeError) as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        sys.exit(2)
