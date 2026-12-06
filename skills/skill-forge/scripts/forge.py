#!/usr/bin/env python3
"""Skill Forge deterministic gates. Standard library only; not an LLM evaluation harness.

Usage: python scripts/forge.py <command> --root /path/to/target-skill ...
"""
from __future__ import annotations

import contextlib
import argparse
import hashlib
import industrial
import datetime as dt
import json
import os
from pathlib import Path
import re
import time
import shlex
import shutil
import subprocess
import sys

STATE_REL = '.skillforge/state.json'
VALID_PHASES = {'INTAKE', 'WAIT_RECONFIRM', 'RED', 'DRAFT', 'EVAL',
                'AWAIT_FEEDBACK', 'APPROVED', 'RELEASED'}
PROTECTED = {'.env', '.env.local', '.env.production'}
ALLOWED_TOP = {'SKILL.md', 'README.md', 'README.zh-CN.md', '.gitignore',
               'scripts', 'references', 'assets', 'tests', 'evals', 'agents',
               'manifest.yaml', 'skill.lock', 'skillctl', '.env.example', 'config',
               'schemas', 'experiments', 'evaluation', 'migration', 'CHANGELOG.md',
               'TEST_REPORT.md', 'PACKAGE_MANIFEST.json'}


class GateError(Exception):
    pass


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def root_of(args):
    return Path(args.root).expanduser().resolve()


def state_path(root):
    return root / STATE_REL


def load(root):
    p = state_path(root)
    if not p.exists():
        raise GateError(f'Not initialized: {p}. Run init first.')
    st = json.loads(p.read_text(encoding='utf-8'))
    if st.get('phase') not in VALID_PHASES:
        raise GateError('Unknown phase; state may be corrupted')
    return st


def save(root, st, event, detail=None):
    st['updated_at'] = now()
    st.setdefault('audit', []).append({'time': now(), 'event': event, 'detail': detail or {}})
    p = state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(st, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(p)


def require(st, *phases):
    if st['phase'] not in phases:
        raise GateError(f"Phase {st['phase']}; expected one of: {', '.join(phases)}")


def git(root, *args, check=True):
    proc = subprocess.run(['git', *args], cwd=root, capture_output=True, text=True)
    if check and proc.returncode:
        raise GateError(f"git {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()}")
    return proc


def git_root(root):
    p = git(root, 'rev-parse', '--show-toplevel', check=False)
    return Path(p.stdout.strip()).resolve() if p.returncode == 0 else None


def git_ready(root, require_repo=True):
    issues = []
    if not shutil.which('git'):
        issues.append('git is not installed')
        return issues
    actual = git_root(root)
    if require_repo and actual != root:
        issues.append('target root must be the Git repository root (standalone skill repo)')
    for key in ('user.name', 'user.email'):
        p = git(root, 'config', '--get', key, check=False)
        if p.returncode or not p.stdout.strip():
            issues.append(f'git {key} not configured')
    if not os.access(root, os.W_OK):
        issues.append('repository directory is not writable')
    return issues


def status_paths(root):
    """Reject rename-style status; safer than guessing Git porcelain parsing."""
    raw = git(root, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--no-renames').stdout
    return [entry[3:] for entry in raw.split('\0') if entry]


def path_allowed(root, relative):
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts or not path.parts:
        return False
    if path.parts[0] not in ALLOWED_TOP:
        return False
    if any(p in PROTECTED or (p.startswith('.env') and p != '.env.example') for p in path.parts):
        return False
    real = (root / path).resolve()
    try:
        real.relative_to(root)
    except ValueError:
        return False
    # Avoid adding symlinks to the artifact; external paths must never be staged.
    if any((root.joinpath(*path.parts[:i])).is_symlink() for i in range(1, len(path.parts) + 1)):
        return False
    if any(p in {'__pycache__', '.git', '.skillrun', '.skillforge'} or p.endswith(('.pyc', '.pem', '.key')) for p in path.parts):
        return False
    return True


def reviewed_files(root):
    for top in sorted(ALLOWED_TOP):
        source = root / top
        files = source.rglob('*') if source.is_dir() and not source.is_symlink() else [source]
        for file in files:
            rel = file.relative_to(root).as_posix()
            if path_allowed(root, rel) and file.is_file():
                yield rel, file


def fingerprint(root):
    records = [(rel, bool(file.stat().st_mode & 0o111), hashlib.sha256(file.read_bytes()).hexdigest())
               for rel, file in reviewed_files(root)]
    return hashlib.sha256(json.dumps(sorted(records)).encode()).hexdigest()


def check_candidate(root, st):
    if st.get('candidate_digest') != fingerprint(root):
        raise GateError('Candidate changed or predates content binding. Run recheck, begin-eval and repeat candidate evaluation.')


def stage_only_allowlist(root):
    changed = status_paths(root)
    violations = [p for p in changed if not path_allowed(root, p)]
    if violations:
        raise GateError('Disallowed/unreviewed changes: ' + ', '.join(violations))
    tracked = git(root, 'ls-files', '-z').stdout.split('\0')
    if any(name and not path_allowed(root, name) for name in tracked):
        raise GateError('Tracked files outside release policy; review the index inventory')
    available = set(git(root, 'ls-files', '--cached', '--others', '--exclude-standard', '-z').stdout.split('\0'))
    missing = [rel for rel, _ in reviewed_files(root) if rel not in available]
    if missing:
        raise GateError('Reviewed files excluded by Git ignore rules: ' + ', '.join(missing))
    already = git(root, 'diff', '--cached', '--name-only').stdout.strip()
    if already:
        raise GateError('Index already has staged changes; refusing to mix unrelated work')
    if changed:
        git(root, 'add', '--', *changed)
    return changed


def init_cmd(args):
    root = root_of(args)
    root.mkdir(parents=True, exist_ok=True)
    if state_path(root).exists():
        raise GateError('Workspace already initialized; use status')
    gi = root / '.gitignore'
    if not gi.exists():
        gi.write_text('.skillforge/\n.env\n.env.*\n!.env.example\n.skillrun/\n__pycache__/\n*.pyc\n', encoding='utf-8')
    else:
        contents = gi.read_text(encoding='utf-8')
        needed = ['.skillforge/', '.env', '.env.*']
        if any(x not in contents.splitlines() for x in needed):
            raise GateError('Add .skillforge/ and .env ignore patterns manually before init')
    rules = gi.read_text().splitlines()
    with gi.open('a') as f:
        for rule in ('!.env.example', '.skillrun/'):
            if rule not in rules:
                f.write('\n' + rule + '\n')
    st = {'schema': 1, 'created_at': now(), 'phase': 'INTAKE', 'assessment': None,
          'plan': None, 'runs': {'baseline': {}, 'candidate': {}}, 'review': None,
          'approval': None, 'release': None, 'audit': []}
    save(root, st, 'init')
    emit({'phase': st['phase'], 'workspace': str(root)})


def assess_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'INTAKE')
    st['assessment'] = {'decision': args.decision, 'reason': args.reason,
                        'alternatives': args.alternatives, 'at': now()}
    st['phase'] = 'WAIT_RECONFIRM' if args.decision == 'not-needed' else 'RED'
    save(root, st, 'assess', st['assessment'])
    emit({'phase': st['phase'], 'instruction': (
        'Tell user why a prompt/SOP/script may suffice, then ask explicitly whether they still want a skill; STOP.'
        if args.decision == 'not-needed' else 'Create pressure cases and record WITHOUT-skill baseline BEFORE drafting.')})


def reconfirm_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'WAIT_RECONFIRM')
    if len(args.user_quote.strip()) < 2:
        raise GateError('A literal user confirmation quote is required')
    st['assessment']['user_override_quote'] = args.user_quote.strip()
    st['phase'] = 'RED'
    save(root, st, 'user_reconfirmed', {'quote': args.user_quote})
    emit({'phase': 'RED', 'warning': 'The CLI records a quote; it cannot authenticate whether a user actually said it.'})


def validate_plan(plan):
    cases = plan.get('cases')
    if not isinstance(cases, list) or not cases:
        raise GateError('Plan requires nonempty cases[]')
    ids = set()
    for case in cases:
        if not all(isinstance(case.get(x), str) and case[x].strip() for x in ('id', 'prompt', 'expected')):
            raise GateError('Every case needs id, prompt and expected')
        cid = case['id']
        if cid in ids or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', cid):
            raise GateError('Case IDs must be unique, short, alphanumeric, underscores or hyphens')
        ids.add(cid)
        kind = case.get('judge')
        if kind not in ('code', 'human'):
            raise GateError(f'Case {cid}: judge must be code or human')
        if kind == 'code':
            argv = case.get('argv')
            if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
                raise GateError(f'Case {cid}: code judge requires nonempty argv[]')
        if kind == 'human' and not case.get('reason_not_automatable'):
            raise GateError(f'Case {cid}: explain why not reliably automatable')
    return cases


def plan_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'RED')
    plan = json.loads(Path(args.file).read_text(encoding='utf-8'))
    validate_plan(plan)
    st['plan'] = plan
    st['runs'] = {'baseline': {}, 'candidate': {}}
    save(root, st, 'evaluation_plan', {'cases': [x['id'] for x in plan['cases']]})
    emit({'phase': st['phase'], 'cases': len(plan['cases']),
          'next': 'Run WITHOUT-skill baseline for every case; record failures verbatim.'})


def lookup_case(st, case_id):
    if not st.get('plan'):
        raise GateError('Create evaluation plan first')
    for c in st['plan']['cases']:
        if c['id'] == case_id:
            return c
    raise GateError(f'Unknown case id: {case_id}')


def record_cmd(args):
    root = root_of(args)
    st = load(root)
    if args.side == 'baseline':
        require(st, 'RED', 'EVAL')
    else:
        require(st, 'EVAL')
    case = lookup_case(st, args.case)
    if case['judge'] != 'human':
        raise GateError('For code judge use run-tests, not subjective record')
    if args.score < 1 or args.score > 5:
        raise GateError('Score must be from 1 to 5')
    st['runs'][args.side][args.case] = {'judge': 'human', 'score': args.score,
                                       'passed': args.passed == 'yes',
                                       'evidence': args.evidence, 'at': now()}
    save(root, st, 'human_result', {'side': args.side, 'case': args.case, 'score': args.score})
    emit({'recorded': args.case, 'side': args.side, 'score': args.score})


def resolve_artifact_path(artifact_root, case_id):
    # Test output for each case must live in its own directory.
    p = (artifact_root / case_id).resolve()
    try:
        p.relative_to(artifact_root)
    except ValueError:
        raise GateError('Invalid artifact path')
    if not p.is_dir():
        raise GateError(f'Case artifact directory missing: {p}')
    return p


def run_tests_cmd(args):
    root = root_of(args)
    st = load(root)
    if args.side == 'baseline':
        require(st, 'RED', 'EVAL')
    else:
        require(st, 'EVAL')
    if not st.get('plan'):
        raise GateError('Plan required')
    artifact_root = Path(args.artifacts).expanduser().resolve()
    if not artifact_root.is_dir():
        raise GateError('Artifacts directory missing')
    outputs = []
    for case in st['plan']['cases']:
        if case['judge'] != 'code':
            continue
        case_dir = resolve_artifact_path(artifact_root, case['id'])
        argv = [v.replace('{artifact_dir}', str(case_dir)) for v in case['argv']]
        if any('{artifact_dir}' in v for v in argv):
            raise GateError('Unresolved artifact_dir variable')
        started = time.monotonic()
        try:
            p = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=args.timeout)
            passed, stderr, stdout = p.returncode == 0, p.stderr[-1200:], p.stdout[-1200:]
            code = p.returncode
        except (subprocess.TimeoutExpired, FileNotFoundError, PermissionError) as exc:
            passed, code, stderr, stdout = False, None, str(exc), ''
        # Contract: 0=assertions pass, 1=assertions fail, anything else=broken evaluator.
        # A missing script (python exits 2) is NOT evidence that an agent failed the task.
        evidence_valid = code in (0, 1)
        result = {'judge': 'code', 'passed': passed, 'evidence_valid': evidence_valid,
                  'duration_seconds': round(time.monotonic() - started, 6),
                  'returncode': code, 'stdout': stdout,
                  'stderr': stderr, 'argv': argv, 'at': now(), 'artifact_dir': str(case_dir)}
        st['runs'][args.side][case['id']] = result
        outputs.append({'id': case['id'], 'side': args.side, 'passed': passed,
                        'evidence_valid': evidence_valid, 'returncode': code})
        if args.export and evidence_valid:
            export_path = Path(args.export).expanduser().resolve()
            export_path.parent.mkdir(parents=True, exist_ok=True)
            with export_path.open('a', encoding='utf-8') as f:
                f.write(json.dumps({'case': case['id'], 'side': args.side, 'passed': passed,
                                    'evaluator_seconds': result['duration_seconds'], 'at': now()}, ensure_ascii=False) + '\n')
    save(root, st, 'code_tests', {'side': args.side, 'results': outputs})
    emit({'results': outputs, 'warning': 'Commands in eval plan execute locally: review them before running.'})


def draft_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'RED')
    if not st.get('plan'):
        raise GateError('Create plan first')
    missing = [c['id'] for c in st['plan']['cases'] if c['id'] not in st['runs']['baseline']]
    if missing:
        raise GateError('Baseline missing cases: ' + ', '.join(missing))
    invalid = [c['id'] for c in st['plan']['cases']
               if c['judge'] == 'code' and not st['runs']['baseline'][c['id']].get('evidence_valid')]
    if invalid:
        raise GateError('Broken code evaluators cannot serve as failing RED baselines: ' + ', '.join(invalid))
    failed = [c['id'] for c in st['plan']['cases'] if not st['runs']['baseline'][c['id']]['passed']]
    if not failed:
        raise GateError('No failing baseline: reassess need for skill; do not claim Superpowers RED')
    st['phase'] = 'DRAFT'
    save(root, st, 'red_confirmed', {'failed_cases': failed})
    emit({'phase': st['phase'], 'red_failures': failed,
          'next': 'Write minimal SKILL.md addressing observed failures; then run begin-eval.'})


def begin_eval_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'DRAFT')
    if not (root / 'SKILL.md').exists():
        raise GateError('SKILL.md not found; create the draft first')
    st['candidate_digest'] = fingerprint(root)
    st['phase'] = 'EVAL'
    save(root, st, 'candidate_ready')
    emit({'phase': st['phase'], 'next': 'Run WITH-skill candidate cases, then review.'})


def review_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'EVAL')
    check_candidate(root, st)
    all_cases = st['plan']['cases']
    missing = [(side, c['id']) for side in ('baseline', 'candidate')
               for c in all_cases if c['id'] not in st['runs'][side]]
    if missing:
        raise GateError(f'Incomplete A/B results: {missing}')
    invalid = [(side, c['id']) for side in ('baseline', 'candidate')
               for c in all_cases if c['judge'] == 'code' and not st['runs'][side][c['id']].get('evidence_valid')]
    if invalid:
        raise GateError(f'Broken code evaluators (not agent outcomes): {invalid}')
    rows = []
    regressions = []
    for c in all_cases:
        b, a = st['runs']['baseline'][c['id']], st['runs']['candidate'][c['id']]
        row = {'case': c['id'], 'judge': c['judge'], 'baseline_pass': b['passed'],
               'candidate_pass': a['passed']}
        if c['judge'] == 'human':
            row['baseline_score'], row['candidate_score'] = b['score'], a['score']
            row['delta'] = a['score'] - b['score']
        if (b['passed'] and not a['passed']) or (c['judge'] == 'human' and a['score'] < b['score']):
            regressions.append(c['id'])
        rows.append(row)
    automated_failed = [c['id'] for c in all_cases if c['judge'] == 'code'
                        and not st['runs']['candidate'][c['id']]['passed']]
    candidate_failed = [c['id'] for c in all_cases if not st['runs']['candidate'][c['id']]['passed']]
    st['review'] = {'at': now(), 'rows': rows, 'regressions': regressions,
                    'automated_failures': automated_failed, 'candidate_failures': candidate_failed,
                    'status': 'blocked' if candidate_failed or regressions else 'needs_user_review'}
    st['phase'] = 'AWAIT_FEEDBACK'
    save(root, st, 'review', {'status': st['review']['status']})
    emit({'phase': st['phase'], 'review': st['review'],
          'next': 'Show A/B results and artifacts to the user. Invite explicit feedback / good-enough judgment.'})


def feedback_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'AWAIT_FEEDBACK')
    if len(args.user_quote.strip()) < 2:
        raise GateError('Requires explicit user feedback quote')
    if args.decision == 'improve':
        st.setdefault('feedback_history', []).append({'quote': args.user_quote, 'at': now(),
                                                      'review': st['review']})
        st['runs']['candidate'] = {}
        st['review'] = None
        st['phase'] = 'DRAFT'
        save(root, st, 'feedback_improve', {'quote': args.user_quote})
        emit({'phase': 'DRAFT', 'next': 'REFACTOR based on failures; rerun candidate and regression cases.'})
    else:
        if st['review']['status'] == 'blocked':
            raise GateError('Cannot approve: candidate failures or regressions; fix, retest, or modify cases with evidence')
        st['approval'] = {'quote': args.user_quote, 'at': now()}
        st['phase'] = 'APPROVED'
        save(root, st, 'user_good_enough', {'quote': args.user_quote})
        emit({'phase': 'APPROVED', 'warning': 'User quote is a recorded assertion, not authenticated by this CLI.'})


def check_skill_metadata(root):
    data = (root / 'SKILL.md').read_text(encoding='utf-8')
    if not data.startswith('---\n') or '\n---\n' not in data[4:]:
        raise GateError('SKILL.md needs YAML frontmatter with name and description')
    frontmatter = data.split('\n---\n', 1)[0].split('\n', 1)[1]
    match = re.search(r'^name:\s*([^\s]+)\s*$', frontmatter, flags=re.M)
    desc = re.search(r'^description:\s*(.*)$', frontmatter, flags=re.M)
    if not match or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', match.group(1)) or len(match.group(1)) > 64:
        raise GateError('Invalid skill name')
    if match.group(1) != root.name:
        raise GateError('Skill name must match the target directory')
    if not desc or not desc.group(1).strip() or len(desc.group(1)) > 1024:
        raise GateError('Invalid skill description')


def release_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'APPROVED')
    if not re.fullmatch(r'v\d+\.\d+\.\d+', args.version):
        raise GateError('Use semantic version such as v0.1.0')
    check_candidate(root, st)
    check_skill_metadata(root)
    if (root / 'manifest.yaml').exists():
        industrial.audit(root, args.artifacts)
        if json.loads((root / 'manifest.yaml').read_text())['version'] != args.version[1:]:
            raise GateError('Manifest version must match release tag')
    if not shutil.which('git'):
        raise GateError('Git missing; cannot versionize')
    if git_root(root) is None:
        if not args.init_git:
            raise GateError('No repository. Rerun with --init-git after user approval')
        git(root, 'init')
    issues = git_ready(root)
    if issues:
        raise GateError('Git preflight failed: ' + '; '.join(issues))
    if git(root, 'tag', '--list', args.version).stdout.strip():
        raise GateError('Version tag already exists')
    changed = stage_only_allowlist(root)
    if changed:
        git(root, 'commit', '-m', f'skill: user-approved {args.version}')
    elif git(root, 'rev-parse', '--verify', 'HEAD', check=False).returncode != 0:
        raise GateError('No content to commit / HEAD absent')
    git(root, 'tag', '-a', args.version, '-m', f'User-approved {args.version}')
    st['phase'] = 'RELEASED'
    st['release'] = {'version': args.version, 'commit': git(root, 'rev-parse', 'HEAD').stdout.strip(), 'at': now()}
    save(root, st, 'release', st['release'])
    emit({'phase': 'RELEASED', 'release': st['release'],
          'note': 'Tag is a release; future self-evolution commits are checkpoints until approved again.'})


def preflight_cmd(args):
    root = root_of(args)
    basic = {'python_available': True, 'git_available': bool(shutil.which('git')),
             'repo_root': str(git_root(root)) if root.is_dir() and shutil.which('git') and git_root(root) else None,
             'directory_writable': os.access(root, os.W_OK),
             'git_issues': git_ready(root) if root.exists() else ['root missing']}
    basic['candidate_worktree'] = not basic['git_issues'] and isolated_candidate(root)
    wrapper_usable = bool(basic['candidate_worktree'])
    basic.update({'wrapper_auto_commit_possible': wrapper_usable,
                  'contract_alone_guarantees_commit': False,
                  'all_write_paths_forced_through_wrapper': False,
                  'guarantee_level': 'wrapper-only' if wrapper_usable else 'unavailable',
                  'warning': ('Commit can be enforced when edits run through forge.py evolve. '
                              'A writable shell/editor may bypass the wrapper, so this environment cannot '
                              'prove that every self-edit triggers a Git commit. Strong enforcement requires '
                              'external mandatory executor/ACL/CI. Notify the user.')})
    emit(basic)


def evolve_cmd(args):
    root = root_of(args)
    st = load(root)
    # Once a version has been released, every subsequent self-change needs a commit,
    # including refactors after user feedback (DRAFT) and further evolution (EVAL).
    require(st, 'RELEASED', 'DRAFT', 'EVAL')
    if not st.get('release'):
        raise GateError('Auto-evolve is only for a previously released skill')
    issues = git_ready(root)
    if issues:
        raise GateError('Cannot guarantee wrapper commit: ' + '; '.join(issues))
    if not isolated_candidate(root):
        raise GateError('Use experiment --dest PARENT/skill-name to create an isolated candidate worktree first')
    dirty = status_paths(root)
    if dirty:
        raise GateError('Start evolution with a clean git working tree: ' + ', '.join(dirty))
    cmd = list(args.command)
    if cmd and cmd[0] == '--':
        cmd = cmd[1:]
    if not cmd:
        raise GateError('Provide explicit editing command after --')
    if not args.check and not args.manual_review_required:
        raise GateError('Specify --check "python ..." or --manual-review-required')
    p = subprocess.run(cmd, cwd=root)
    if p.returncode:
        raise GateError(f'Edit command failed ({p.returncode}); inspect uncommitted changes')
    changed = status_paths(root)
    if not changed:
        emit({'evolved': False, 'reason': 'No changed tracked/untracked skill files'})
        return
    if any(not path_allowed(root, rel) for rel in changed):
        raise GateError('Unsafe edited files; commit aborted: ' + ', '.join(changed))
    check_results = []
    for spec in args.check:
        argv = shlex.split(spec)
        if not argv:
            raise GateError('Empty check')
        t = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=args.timeout)
        check_results.append({'argv': argv, 'passed': t.returncode == 0,
                              'output': (t.stdout + t.stderr)[-1000:]})
        if t.returncode:
            raise GateError(f'Check failed: {argv}; DO NOT COMMIT; {t.stderr[-500:]}')
    staged = stage_only_allowlist(root)
    suffix = ' [human review pending]' if args.manual_review_required else ' [regression check passed]'
    git(root, 'commit', '-m', 'skill(auto-evolve): ' + args.message + suffix)
    sha = git(root, 'rev-parse', 'HEAD').stdout.strip()
    st['candidate_digest'] = fingerprint(root)
    st['phase'] = 'EVAL'
    st['approval'] = None
    st['review'] = None
    st['runs'] = {'baseline': {}, 'candidate': {}}
    st.setdefault('evolutions', []).append({'commit': sha, 'changed': staged, 'checks': check_results,
                                           'manual_review_required': args.manual_review_required, 'at': now()})
    save(root, st, 'auto_evolution_committed', {'commit': sha, 'next': 'A/B evaluation and user approval'})
    emit({'auto_commit': sha, 'changed': staged, 'phase': 'EVAL',
          'warning': 'Committed checkpoint, not a new user-approved release. Rerun A/B vs previous tagged version.'})


def status_cmd(args):
    root = root_of(args)
    st = load(root)
    emit({'phase': st['phase'], 'assessment': st['assessment'],
          'cases': [c['id'] for c in st['plan']['cases']] if st['plan'] else [],
          'runs_count': {k: len(v) for k, v in st['runs'].items()}, 'review': st['review'],
          'approval': st['approval'], 'release': st['release'],
          'evolutions': st.get('evolutions', [])})


def isolated_candidate(root):
    gitdir = git(root, 'rev-parse', '--absolute-git-dir').stdout.strip()
    common = git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip()
    return gitdir != common and git(root, 'branch', '--show-current').stdout.strip().startswith('forge/')


def experiment_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'RELEASED')
    dest = Path(args.dest).resolve()
    if dest.exists() or dest.name != root.name or dest.is_relative_to(root):
        raise GateError('Choose a new external directory ending in the same skill name')
    dest.parent.mkdir(parents=True, exist_ok=True)
    if git(root, 'rev-parse', 'HEAD').stdout.strip() != st['release']['commit'] or status_paths(root):
        raise GateError('Start from a clean released revision')
    branch = 'forge/experiment-' + str(time.time_ns())
    git(root, 'worktree', 'add', '-b', branch, str(dest), st['release']['commit'])
    try:
        save(dest, st, 'experiment', {'base': st['release']['commit']})
    except Exception:
        git(root, 'worktree', 'remove', '--force', str(dest))
        git(root, 'branch', '-d', branch)
        raise
    emit({'root': str(dest), 'branch': branch, 'base': st['release']['commit']})


def recheck_cmd(args):
    root = root_of(args)
    st = load(root)
    require(st, 'APPROVED', 'EVAL', 'AWAIT_FEEDBACK')
    st.update(phase='DRAFT', review=None, approval=None, candidate_digest=None)
    st['runs']['candidate'] = {}
    save(root, st, 'recheck')
    emit({'phase': 'DRAFT'})


def scaffold_cmd(args):
    root = root_of(args)
    require(load(root), 'DRAFT')
    emit(industrial.write_demo(root, existing=True))


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)

    def add(name):
        s = sub.add_parser(name)
        s.add_argument('--root', default='.', help='Standalone target skill root')
        return s

    add('init').set_defaults(func=init_cmd)
    s = add('assess'); s.add_argument('--decision', choices=('build', 'not-needed'), required=True)
    s.add_argument('--reason', required=True); s.add_argument('--alternatives', default='')
    s.set_defaults(func=assess_cmd)
    s = add('reconfirm'); s.add_argument('--user-quote', required=True); s.set_defaults(func=reconfirm_cmd)
    s = add('plan'); s.add_argument('--file', required=True); s.set_defaults(func=plan_cmd)
    s = add('record'); s.add_argument('--side', choices=('baseline', 'candidate'), required=True)
    s.add_argument('--case', required=True); s.add_argument('--score', type=int, required=True)
    s.add_argument('--passed', choices=('yes', 'no'), required=True)
    s.add_argument('--evidence', required=True); s.set_defaults(func=record_cmd)
    s = add('run-tests'); s.add_argument('--side', choices=('baseline', 'candidate'), required=True)
    s.add_argument('--artifacts', required=True); s.add_argument('--timeout', type=int, default=90)
    s.add_argument('--export', help='Append observed trial results to JSONL for benchmark.py')
    s.set_defaults(func=run_tests_cmd)
    add('draft').set_defaults(func=draft_cmd)
    add('begin-eval').set_defaults(func=begin_eval_cmd)
    add('review').set_defaults(func=review_cmd)
    s = add('feedback'); s.add_argument('--decision', choices=('improve', 'good-enough'), required=True)
    s.add_argument('--user-quote', required=True); s.set_defaults(func=feedback_cmd)
    s = add('release'); s.add_argument('--version', required=True); s.add_argument('--init-git', action='store_true')
    s.add_argument('--artifacts', type=Path, help='Offline artifact directory for industrial target')
    s.set_defaults(func=release_cmd)
    add('preflight').set_defaults(func=preflight_cmd)
    s = add('evolve'); s.add_argument('--message', required=True)
    s.add_argument('--check', action='append', default=[], help='Command run before commit; shell parsed, not executed via shell')
    s.add_argument('--manual-review-required', action='store_true')
    s.add_argument('--timeout', type=int, default=90)
    s.add_argument('command', nargs=argparse.REMAINDER)
    s.set_defaults(func=evolve_cmd)
    s = add('experiment'); s.add_argument('--dest', required=True); s.set_defaults(func=experiment_cmd)
    add('example').set_defaults(func=lambda a: emit(industrial.write_demo(root_of(a))))
    add('scaffold').set_defaults(func=scaffold_cmd)
    s = add('audit-industrial'); s.add_argument('--artifacts', type=Path)
    s.set_defaults(func=lambda a: emit(industrial.audit(root_of(a), a.artifacts)))
    add('recheck').set_defaults(func=recheck_cmd)
    add('status').set_defaults(func=status_cmd)
    return parser


@contextlib.contextmanager
def serialize(args):
    if args.action in ('preflight', 'status', 'example', 'audit-industrial'):
        yield
        return
    root = root_of(args)
    folder = state_path(root).parent
    if args.action == 'init':
        folder.mkdir(parents=True, exist_ok=True)
    if not folder.exists():
        raise GateError('Run init first')
    with (folder / 'writer.lock').open('a+b') as handle:
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise GateError('Another factory command is running; retry after it finishes') from exc
        yield


def main():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '_shared'))
        from skill_cli import setup_stdio
        setup_stdio()
    except ImportError:
        pass  # standalone copy: ASCII-only error paths still work
    args = cli().parse_args()
    try:
        with serialize(args):
            args.func(args)
    except (GateError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({'error': str(exc), 'ok': False}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)


if __name__ == '__main__':
    main()
