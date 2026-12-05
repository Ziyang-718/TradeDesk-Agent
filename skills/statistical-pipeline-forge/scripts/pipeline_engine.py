"""Declarative local DAG adapter; sequential, trusted scripts, no cache or retries.

This module owns orchestration, not scientific method selection. The old
regression runner remains a compatibility adapter. Each stage communicates
through files and explicit contracts, allowing independent Python/R runtimes.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import tempfile
import uuid
from pathlib import Path

from pipeline_contracts import validate_contract, validate_product
from execution_logs import run_logged
from analysis_context import inspect_plan,boundary_html,split_ranges
from numeric_checks import SubprocessFailed,ArtifactRefused,failure


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def save(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_spec(path: Path) -> dict:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate configuration key')
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError('nonfinite configuration constant')

    if path.stat().st_size > 1024 * 1024:
        raise ValueError('pipeline configuration exceeds 1 MiB')
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=pairs, parse_constant=reject_constant)


def relative_path(value: str) -> Path:
    if not isinstance(value, str) or not value or '\\' in value:
        raise ValueError('portable relative POSIX path required')
    result = Path(value)
    if result.is_absolute() or '..' in result.parts or result == Path('.'):
        raise ValueError('path escapes declared root')
    return result


def local_file(root: Path, relative: str) -> Path:
    path = root / relative_path(relative)
    if any(part.is_symlink() for part in [path, *path.parents] if part.is_relative_to(root)):
        raise ValueError('symlink input refused')
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('local input absent or outside experiment')
    return path


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,62}', value):
        raise ValueError('invalid pipeline identifier')


def positive_seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 3600:
        raise ValueError('timeout must be finite, positive and <=3600 seconds')


def plan(spec: dict) -> dict:
    """Pure validation/topological planning. Never opens data or executes code."""
    if not isinstance(spec, dict) or set(spec) - {'schema_version', 'id', 'sources', 'stages', 'max_seconds', 'study'}:
        raise ValueError('unknown pipeline configuration fields')
    if type(spec.get('schema_version')) is not int or spec['schema_version'] != 1:
        raise ValueError('unsupported pipeline version')
    identifier(spec.get('id'))
    positive_seconds(spec.get('max_seconds', 600))
    sources = spec.get('sources', {})
    stages = spec.get('stages')
    if not isinstance(sources, dict) or len(sources) > 32 or not isinstance(stages, list) or not 1 <= len(stages) <= 64:
        raise ValueError('invalid source/stage collection')
    for name, source in sources.items():
        identifier(name)
        if not isinstance(source, dict) or not {'path', 'sha256'} <= set(source) or set(source) - {'path', 'sha256', 'access'}:
            raise ValueError('source requires relative path and pinned checksum')
        if 'access' in source and source['access'] not in ('public', 'development', 'final-labels', 'mixed-labels'):
            raise ValueError('invalid source access class')
        relative_path(source['path'])
        if not isinstance(source['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', source['sha256']):
            raise ValueError('source checksum must be pinned')
    by_id = {}
    for stage in stages:
        if not isinstance(stage, dict) or set(stage) - {'id', 'needs', 'engine', 'entrypoint', 'inputs', 'params', 'products', 'timeout', 'role'}:
            raise ValueError('unknown stage fields')
        if 'role' in stage and stage['role'] not in ('prepare', 'split', 'fit', 'select', 'evaluate', 'report'):
            raise ValueError('invalid stage role')
        identifier(stage.get('id'))
        if stage['id'] in by_id:
            raise ValueError('duplicate stage')
        if stage.get('engine') not in ('python', 'r'):
            raise ValueError('unsupported stage runtime')
        entry = relative_path(stage.get('entrypoint'))
        if not entry.parts or entry.parts[0] != 'src' or entry.suffix != ('.py' if stage['engine'] == 'python' else '.R'):
            raise ValueError('stage entrypoint must match runtime inside src')
        needs = stage.get('needs', [])
        if not isinstance(needs, list) or not all(isinstance(n, str) for n in needs) or len(set(needs)) != len(needs):
            raise ValueError('invalid dependency list')
        for n in needs:
            identifier(n)
        positive_seconds(stage.get('timeout', 120))
        params = stage.get('params', {})
        if not isinstance(params, dict) or len(json.dumps(params, allow_nan=False)) > 65536:
            raise ValueError('params must be a bounded JSON object')
        inputs = stage.get('inputs', {})
        products = stage.get('products')
        if not isinstance(inputs, dict) or not isinstance(products, dict) or not 1 <= len(products) <= 32:
            raise ValueError('stage requires explicit input/product mapping')
        paths = []
        for name, product in products.items():
            identifier(name)
            if not isinstance(product, dict) or not {'path', 'contract'} <= set(product) or set(product) - {'path', 'contract', 'access'}:
                raise ValueError('product requires path and contract')
            if 'access' in product and product['access'] not in ('public', 'development', 'final-labels', 'mixed-labels'):
                raise ValueError('invalid product access class')
            path = relative_path(product['path'])
            # Stage protocol files and code are outside the out directory.
            paths.append(path.as_posix())
            validate_contract(product['contract'])
        if len(set(paths)) != len(paths):
            raise ValueError('products cannot alias one output path')
        by_id[stage['id']] = stage
    for stage in stages:
        if any(n not in by_id or n == stage['id'] for n in stage.get('needs', [])):
            raise ValueError('unknown/self dependency')
        for name, reference in stage.get('inputs', {}).items():
            identifier(name)
            if not isinstance(reference, dict):
                raise ValueError('input reference must be declarative')
            if set(reference) == {'source'}:
                if reference['source'] not in sources:
                    raise ValueError('unknown source reference')
            elif set(reference) == {'stage', 'product'}:
                upstream = reference['stage']
                if upstream not in stage.get('needs', []) or reference['product'] not in by_id[upstream]['products']:
                    raise ValueError('input reference must match declared dependency product')
            else:
                raise ValueError('invalid input reference')
    order = []
    remaining = set(by_id)
    while remaining:
        ready = sorted(name for name in remaining if set(by_id[name].get('needs', [])) <= set(order))
        if not ready:
            raise ValueError('dependency cycle')
        order.extend(ready)
        remaining.difference_update(ready)
    planned = {'pipeline_id': spec['id'], 'order': order, 'edges': [[n, stage['id']] for stage in stages for n in stage.get('needs', [])], 'execution': 'sequential topological order', 'automatic_retry': False, 'cache': False}
    if 'study' in spec:
        study = spec['study']
        if not isinstance(study, dict) or not {'protocol', 'observations'} <= set(study) or set(study) - {'protocol', 'observations', 'availability'}:
            raise ValueError('study requires protocol and observation source')
        relative_path(study['protocol'])
        for key in ('observations', 'availability'):
            if key in study and study[key] not in sources:
                raise ValueError('unknown study metadata source')
        from study_guard import validate_flow
        validate_flow(spec, planned)
    return planned


def choose_runtime(project, engine, args):
    if engine == 'r':
        return args.rscript or shutil.which('Rscript')
    if args.python:
        return args.python
    local = project / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    return str(local) if local.is_file() else sys.executable


def source_snapshot(out, spec, name):
    suffix = Path(spec['sources'][name]['path']).suffix
    return out / 'sources' / (name + suffix)

def stage_products(directory,definitions):
    products={alias:validate_product(directory,p['path'],p['contract']) for alias,p in definitions.items()}
    declared={relative_path(p['path']).as_posix() for p in definitions.values()}
    actual=set()
    for path in directory.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):raise ArtifactRefused('nonregular stage output')
        if path.is_file():actual.add(path.relative_to(directory).as_posix())
    if actual!=declared:raise ValueError('undeclared or missing output artifacts')
    return products

def probe_descriptor_access():
    """Exercise wrapped os.open rather than comparing function identities."""
    with tempfile.TemporaryDirectory(prefix='statforge-capability-') as folder:
        root = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            child = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
            os.close(child)
        finally:
            os.close(root)


def execute(project: Path, spec: dict, args, environment: dict, experiment_id: str) -> dict:
    planned = plan(spec)
    positive_seconds(getattr(args, 'timeout', 120))
    try:
        probe_descriptor_access()
    except (OSError, TypeError, NotImplementedError, AttributeError) as error:
        return {'status': 'blocked', 'reason': 'descriptor capability probe failed', 'capability_error': type(error).__name__, 'errno': getattr(error, 'errno', None)}
    # Fail preflight without a run for unavailable/pinned inputs; record all later failures.
    source_paths = {}
    for name, source in spec.get('sources', {}).items():
        path = local_file(project, source['path'])
        if fingerprint(path) != source['sha256']:
            raise ValueError('pipeline source fingerprint mismatch')
        source_paths[name] = path
    for stage in spec['stages']:
        local_file(project, stage['entrypoint'])
    if 'study' in spec:
        from study_guard import load_json, validate_protocol
        validate_protocol(load_json(local_file(project, spec['study']['protocol'])))
    rid = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()) + '-' + uuid.uuid4().hex[:12]
    out = project / 'runs' / rid
    out.mkdir(parents=True, exist_ok=False)
    stages = {s['id']: s for s in spec['stages']}
    records = {name: {'status': 'pending', 'needs': stages[name].get('needs', [])} for name in planned['order']}
    manifest = {'schema_version': 1, 'experiment_id': experiment_id, 'run_id': rid, 'mode': 'pipeline', 'status': 'running', 'started': time.time(), 'production_ready': False, 'pipeline': planned, 'stages': records, 'scientific_status': 'not_evaluated', 'status_source': 'runner', 'scientific_review': 'Execution alone does not validate a statistical claim.'}
    plan_audit=inspect_plan(project / 'analysis-plan.json')
    manifest.update(plan_declared=plan_audit['plan_declared'],plan_audit=plan_audit)
    save(out / 'manifest.json', manifest)
    try:
        save(out / 'pipeline.json', spec)
        manifest['pipeline_sha256'] = fingerprint(out / 'pipeline.json')
        manifest['phase'] = 'snapshot'
        manager = out / 'runner'
        manager.mkdir()
        for filename in ('pipeline_engine.py', 'pipeline_contracts.py', 'execution_logs.py', 'study_guard.py', 'run_evidence.py', 'analysis_context.py', 'numeric_checks.py', 'scientific_contract.py'):
            shutil.copyfile(Path(__file__).parent / filename, manager / filename)
        manifest['orchestrator_sha256'] = {p.name: fingerprint(p) for p in manager.iterdir()}
        source_root = project / 'src'
        if source_root.is_symlink() or any(p.is_symlink() or not (p.is_file() or p.is_dir()) for p in source_root.rglob('*')):
            raise ValueError('invalid source tree')
        shutil.copytree(source_root, out / 'src', ignore=shutil.ignore_patterns('__pycache__', '.venv'))
        manifest['source_tree_sha256'] = {p.relative_to(out).as_posix(): fingerprint(p) for p in (out / 'src').rglob('*') if p.is_file()}
        (out / 'sources').mkdir()
        for name, path in source_paths.items():
            destination = source_snapshot(out, spec, name)
            shutil.copyfile(path, destination)
            destination.chmod(0o444)
            if fingerprint(destination) != spec['sources'][name]['sha256']:
                raise ArtifactRefused('source changed during snapshot')
        manifest['input_sha256'] = {name: source['sha256'] for name, source in spec.get('sources', {}).items()}
        metadata = out / 'metadata'
        metadata.mkdir()
        for name in ('analysis-plan.json', 'experiment.json', 'data-sources.json', 'pyproject.toml', 'requirements-observed.txt', 'requirements.txt', 'requirements.lock', 'uv.lock', 'poetry.lock', 'Pipfile.lock', 'renv.lock'):
            if (project / name).exists():
                shutil.copyfile(local_file(project, name), metadata / name)
        if 'study' in spec:
            shutil.copyfile(local_file(project, spec['study']['protocol']), metadata / 'study-protocol.json')
        plan_audit=inspect_plan(metadata / 'analysis-plan.json')
        manifest.update(plan_declared=plan_audit['plan_declared'],plan_audit=plan_audit)
        manifest['metadata_sha256'] = {p.name: fingerprint(p) for p in metadata.iterdir()}
        if 'study' in spec:
            from study_guard import audit, load_json
            study = spec['study']
            checked = audit(load_json(metadata / 'study-protocol.json'), source_snapshot(out, spec, study['observations']), source_snapshot(out, spec, study['availability']) if study.get('availability') else None)
            summary=split_ranges(source_snapshot(out, spec, study['observations']))
            checked['split_summary']=summary
            manifest['split_summary']=summary
            checked['protocol_sha256'] = fingerprint(metadata / 'study-protocol.json')
            save(out / 'study-audit.json', checked)
            manifest.update(scientific_status='protocol_checks_passed', study_audit_sha256=fingerprint(out / 'study-audit.json'))
        manifest['phase'] = 'execute'
        started = time.monotonic()
        for name in planned['order']:
            stage = stages[name]
            record = records[name]
            if any(records[n]['status'] != 'succeeded' for n in stage.get('needs', [])):
                record.update(status='blocked', reason='dependency not succeeded')
                save(out / 'manifest.json', manifest)
                continue
            remaining = spec.get('max_seconds', 600) - (time.monotonic() - started)
            if remaining <= 0:
                record.update(status='blocked', reason='pipeline time budget exhausted')
                save(out / 'manifest.json', manifest)
                continue
            runtime = choose_runtime(project, stage['engine'], args)
            if not runtime or (not Path(runtime).is_file() and not shutil.which(runtime)):
                record.update(status='blocked', reason='requested runtime unavailable', engine=stage['engine'])
                save(out / 'manifest.json', manifest)
                continue
            folder = out / 'stages' / name
            (folder / 'out').mkdir(parents=True)
            record.update(status='running', started=time.time(), engine=stage['engine'])
            try:
                version = subprocess.run([runtime, '--version'], capture_output=True, text=True, timeout=5)
                record['runtime'] = {'executable': runtime, 'version': (version.stdout or version.stderr).strip()[:4000], 'version_exit_code': version.returncode}
            except (OSError, subprocess.TimeoutExpired):
                record['runtime'] = {'executable': runtime, 'version': None}
            save(out / 'manifest.json', manifest)
            phase='inputs'
            try:
                inputs = {}
                hashes = {}
                for alias, ref in stage.get('inputs', {}).items():
                    if 'source' in ref:
                        path = source_snapshot(out, spec, ref['source'])
                        expected = spec['sources'][ref['source']]['sha256']
                    else:
                        producer = stages[ref['stage']]['products'][ref['product']]
                        path = out / 'stages' / ref['stage'] / 'out' / producer['path']
                        expected = records[ref['stage']]['products'][ref['product']]['sha256']
                    if fingerprint(path) != expected:
                        raise ArtifactRefused('upstream artifact changed')
                    inputs[alias] = str(path)
                    hashes[alias] = expected
                save(folder / 'inputs.json', inputs)
                save(folder / 'params.json', stage.get('params', {}))
                record['inputs_file_sha256'] = fingerprint(folder / 'inputs.json')
                record['params_file_sha256'] = fingerprint(folder / 'params.json')
                env = dict(environment)
                env.update(SF_RUN_DIR=str(folder / 'out'), SF_STAGE_ID=name, SF_INPUTS=str(folder / 'inputs.json'), SF_PARAMS=str(folder / 'params.json'), SF_SEED=str(stage.get('params', {}).get('seed', 2026)), SF_PROJECT_ROOT=str(project), SF_CODE_ROOT=str(out / 'src'))
                command = [runtime] + (['--vanilla'] if stage['engine'] == 'r' else []) + [str(out / stage['entrypoint'])]
                phase='execute'
                process = run_logged(command, cwd=folder / 'out', env=env, log_dir=folder / 'logs', timeout=min(stage.get('timeout', 120), getattr(args, 'timeout', 120), remaining))
                record['exit_code']=process.returncode
                if process.returncode:
                    try:
                        stage_products(folder/'out',stage['products'])
                        record['artifact_diagnostic']={'status':'valid_but_not_accepted'}
                    except Exception as diagnostic:
                        record['artifact_diagnostic']={'status':'invalid','error_type':type(diagnostic).__name__}
                    raise SubprocessFailed('stage subprocess failed')
                phase='validate'
                for alias, path in inputs.items():
                    if fingerprint(Path(path)) != hashes[alias]:
                        raise ValueError('stage modified its input')
                products=stage_products(folder/'out',stage['products'])
                record.update(status='succeeded', input_sha256=hashes, products=products)
                for product in stage['products'].values():
                    (folder / 'out' / product['path']).chmod(0o444)
            except Exception as error:
                record.update(failure(error,phase))
                record.update(status='failed', error_type=type(error).__name__, reason='stage execution or contract failed; inspect trusted code locally')
            finally:
                receipt = folder / 'logs' / 'receipt.json'
                if receipt.is_file():
                    record['execution_receipt_sha256'] = fingerprint(receipt)
                    record['private_logs'] = 'logs/'
                record['ended'] = time.time()
                save(out / 'manifest.json', manifest)
        manifest['phase'] = 'seal'
        if 'study' in spec and fingerprint(metadata / 'study-protocol.json') != manifest['metadata_sha256']['study-protocol.json']:
            raise ValueError('study protocol changed during execution')
        for source_name, source in spec.get('sources', {}).items():
            if fingerprint(source_snapshot(out, spec, source_name)) != source['sha256']:
                raise ArtifactRefused('source snapshot changed during pipeline')
        for stage_name, record in records.items():
            if record['status'] == 'succeeded':
                for product_name, metadata in record['products'].items():
                    product = stages[stage_name]['products'][product_name]
                    actual = validate_product(out / 'stages' / stage_name / 'out', product['path'], product['contract'])
                    if actual['sha256'] != metadata['sha256']:
                        raise ArtifactRefused('completed artifact changed during pipeline')
        states = [r['status'] for r in records.values()]
        manifest['status'] = 'failed' if 'failed' in states else 'blocked' if 'blocked' in states else 'succeeded'
    except Exception as error:
        manifest.update(status='failed', error_type=type(error).__name__, reason='pipeline preparation/finalization failed; raw exception withheld')
        manifest.update(failure(error,manifest.get('phase','setup')))
        if 'study' in spec and manifest['scientific_status'] == 'not_evaluated':
            manifest['scientific_status'] = 'protocol_checks_failed'
        for record in records.values():
            if record['status'] in ('pending', 'running'):
                record.update(status='blocked', reason='pipeline preparation interrupted')
    finally:
        manifest['ended'] = time.time()
        save(out / 'manifest.json', manifest)
    declarations = [dict(stage=name, product=alias, **product['scientific_declaration']) for name, record in records.items() if record['status']=='succeeded' for alias, product in record.get('products', {}).items() if 'scientific_declaration' in product]
    manifest['scientific_declarations'] = declarations
    declaration_html = '<h2>Scientific declarations (not certified)</h2><pre>' + html.escape(json.dumps(declarations, ensure_ascii=False, indent=2)) + '</pre>' if declarations else '<p>No task-family scientific result contract supplied.</p>'
    rows = ''.join('<tr><td>' + html.escape(name) + '</td><td>' + html.escape(r['status']) + '</td><td>' + html.escape(', '.join(r['needs'])) + '</td></tr>' for name, r in records.items())
    try:
        (out / 'report.html').write_text('<!doctype html><meta charset="utf-8"><title>Pipeline run</title><h1>' + html.escape(spec['id']) + '</h1>' + boundary_html(plan_audit,manifest.get('split_summary')) + '<p>Declared DAG; sequential execution. No scientific certification.</p><p>Scientific status: ' + html.escape(manifest['scientific_status']) + '. Private logs are excluded from this report.</p><table><tr><th>Stage</th><th>Status</th><th>Dependencies</th></tr>' + rows + '</table>' + declaration_html, encoding='utf-8')
        manifest['report_sha256'] = fingerprint(out / 'report.html')
        manifest['report_status'] = 'succeeded'
    except Exception as error:
        manifest.update(status='failed', report_status='failed', report_error_type=type(error).__name__)
    save(out / 'manifest.json', manifest)
    if manifest['status'] == 'succeeded':
        try:
            from run_evidence import verify_run
            verify_run(out)
            manifest['evidence_status'] = 'verified'
        except Exception as error:
            manifest.update(status='failed', evidence_status='failed', evidence_error_type=type(error).__name__)
        save(out / 'manifest.json', manifest)
    return {'status': manifest['status'], 'run_id': rid, 'path': str(out), 'plan_declared': manifest['plan_declared'], 'scientific_status': manifest['scientific_status'], 'warnings': [plan_audit['warning']] if plan_audit.get('warning') else []}
