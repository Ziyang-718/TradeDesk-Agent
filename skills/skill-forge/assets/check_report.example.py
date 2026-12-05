#!/usr/bin/env python3
"""Example target-side code evaluator. Copy and adapt; never pretend prose quality is proved."""
import pathlib
import sys


def check(path):
    document = pathlib.Path(path).read_text(encoding='utf-8')
    # A deliberately broken fixture containing only a title must fail.
    required = ['# ', '## 结论', '## 注意事项']
    bad = [token for token in required if token not in document]
    if bad:
        raise AssertionError('Missing required structure: ' + ', '.join(bad))
    if len(document.strip()) < 90:
        raise AssertionError('Document too short')
    print('PASS: structural constraints only')


if __name__ == '__main__':
    check(sys.argv[1])
