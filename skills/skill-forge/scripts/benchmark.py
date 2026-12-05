#!/usr/bin/env python3
"""Aggregate observed A/B evaluation trials. Never fabricate calls or sample statistics."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import statistics
import sys


def compute(path: Path, min_trials: int):
    observations = defaultdict(list)
    with path.open('r', encoding='utf-8') as f:
        for line_number, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                d = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f'Invalid JSON on line {line_number}: {exc}') from exc
            if d.get('side') not in ('baseline', 'candidate') or not d.get('case'):
                raise ValueError(f'Line {line_number} needs side and case')
            if not isinstance(d.get('passed'), bool):
                raise ValueError(f'Line {line_number} passed must be a boolean')
            for metric in ('duration_seconds', 'evaluator_seconds', 'tokens'):
                if metric in d and (isinstance(d[metric], bool) or not isinstance(d[metric], (int, float)) or not math.isfinite(d[metric]) or d[metric] < 0):
                    raise ValueError(f'Line {line_number} invalid {metric}')
            observations[(d['case'], d['side'])].append(d)
    cases = sorted({k[0] for k in observations})
    report = {'cases': [], 'warnings': []}
    for case in cases:
        item = {'case': case}
        for side in ('baseline', 'candidate'):
            items = observations.get((case, side), [])
            if not items:
                report['warnings'].append(f'{case}: no {side} trials; no comparison')
                continue
            n = len(items)
            durations = [x['duration_seconds'] for x in items if 'duration_seconds' in x]
            evaluator_times = [x['evaluator_seconds'] for x in items if 'evaluator_seconds' in x]
            tokens = [x['tokens'] for x in items if 'tokens' in x]
            item[side] = {'n': n, 'pass_rate': sum(x['passed'] for x in items) / n,
                          'mean_duration_seconds': statistics.mean(durations) if durations else None,
                          'stdev_duration_seconds': statistics.stdev(durations) if len(durations) >= 2 else None,
                          'mean_evaluator_seconds': statistics.mean(evaluator_times) if evaluator_times else None,
                          'mean_tokens': statistics.mean(tokens) if tokens else None}
            if n < min_trials:
                report['warnings'].append(f'{case}/{side}: n={n}; below requested min_trials={min_trials}')
        if 'baseline' in item and 'candidate' in item:
            item['pass_rate_delta_pp'] = (item['candidate']['pass_rate'] - item['baseline']['pass_rate']) * 100
        report['cases'].append(item)
    report['method_note'] = ('Trial observations only; uncontrolled model sampling, unequal inputs, small samples, '
                             'and missing independent contexts limit conclusions. No synthetic metrics.')
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input', required=True, help='JSONL with case, side, passed, optional duration_seconds/tokens')
    ap.add_argument('--min-trials', type=int, default=3)
    args = ap.parse_args()
    if args.min_trials < 1:
        raise ValueError('min-trials must be positive')
    print(json.dumps(compute(Path(args.input), args.min_trials), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        sys.exit(2)
