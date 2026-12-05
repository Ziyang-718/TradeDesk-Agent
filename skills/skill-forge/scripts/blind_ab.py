#!/usr/bin/env python3
"""Create unlabeled A/B folders from baseline and candidate artifacts; private map stored elsewhere."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import shutil
import sys


def reject_symlinks(path: Path) -> None:
    for p in [path, *path.rglob('*')]:
        if p.is_symlink():
            raise ValueError(f'Symlink forbidden in blind review input: {p}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True)
    parser.add_argument('--candidate', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--private-mapping', required=True)
    args = parser.parse_args()
    baseline, candidate = Path(args.baseline).resolve(), Path(args.candidate).resolve()
    out = Path(args.out).resolve()
    mapping_path = Path(args.private_mapping).resolve()
    if not baseline.is_dir() or not candidate.is_dir():
        raise ValueError('Both source artifact directories must exist')
    if baseline == candidate:
        raise ValueError('Baseline and candidate cannot be the same directory')
    if out.exists() or mapping_path.exists():
        raise ValueError('Output or mapping already exists; refuse overwrite')
    if mapping_path == out or out in mapping_path.parents or mapping_path in out.parents:
        raise ValueError('Private mapping must be outside the shareable A/B directory')
    for src in (baseline, candidate):
        if out == src or src in out.parents or out in src.parents:
            raise ValueError('Output must not be nested inside source or vice versa')
        reject_symlinks(src)
    baseline_cases = {p.name for p in baseline.iterdir() if p.is_dir()}
    candidate_cases = {p.name for p in candidate.iterdir() if p.is_dir()}
    if not baseline_cases or baseline_cases != candidate_cases:
        raise ValueError('Need identical non-empty case directories in both conditions')
    mapping = {}
    out.mkdir(parents=True)
    try:
        for cid in sorted(baseline_cases):
            labels = ['A', 'B']
            secrets.SystemRandom().shuffle(labels)
            case_out = out / cid
            shutil.copytree(baseline / cid, case_out / labels[0])
            shutil.copytree(candidate / cid, case_out / labels[1])
            mapping[cid] = {labels[0]: 'baseline', labels[1]: 'candidate'}
        mapping_path.parent.mkdir(parents=True, exist_ok=True)
        # Mode 0600 where supported; the user is responsible for storing this out of sight.
        with open(mapping_path, 'x', encoding='utf-8', opener=lambda path, flags: __import__('os').open(path, flags, 0o600)) as f:
            json.dump(mapping, f, indent=2, ensure_ascii=False)
        print(json.dumps({'cases': len(mapping), 'review_dir': str(out),
                          'private_mapping': str(mapping_path),
                          'warning': 'Keep private mapping hidden until after user ratings.'}, ensure_ascii=False))
    except Exception:
        shutil.rmtree(out, ignore_errors=True)
        raise


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        sys.exit(2)
