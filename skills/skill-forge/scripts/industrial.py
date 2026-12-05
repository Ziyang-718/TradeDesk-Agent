"""Generate and inspect the optional JSON-compatible YAML industrial profile."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

TEMPLATE = Path(__file__).resolve().parents[1] / 'assets/industrial'
NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
REQUIRED = {'discover', 'doctor', 'init', 'deploy', 'validate', 'export', 'import', 'rollback'}


def write_demo(root, existing=False):
    if root.exists() and not existing:
        raise ValueError('example needs a new destination')
    if not NAME.fullmatch(root.name) or len(root.name) > 64:
        raise ValueError('target basename must be a valid skill name')
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as stage:
        folder = Path(stage) / root.name
        shutil.copytree(TEMPLATE, folder, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        entry = folder / 'SKILL.template.md'
        (folder / 'SKILL.md').write_text(entry.read_text().replace('name: case-catalog\n', f'name: {root.name}\n'))
        entry.unlink()
        manifest = folder / 'manifest.yaml'
        data = json.loads(manifest.read_text())
        data['name'] = root.name
        manifest.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
        if not existing:
            (folder / '.gitignore').write_text('.skillforge/\n.skillrun/\n.env\n.env.*\n!.env.example\n__pycache__/\n*.pyc\n')
            folder.rename(root)
        else:
            # Draft targets may already contain tests and scripts. Do not overwrite their resources.
            files = [p for p in folder.rglob('*') if p.is_file()]
            created = []
            try:
                for source in files:
                    dest = root / source.relative_to(folder)
                    if any(p.is_symlink() for p in (dest, *dest.parents) if p.is_relative_to(root)):
                        raise ValueError('target contains a symlink')
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    with dest.open('xb') as out:
                        created.append(dest)
                        out.write(source.read_bytes())
                    shutil.copymode(source, dest)
            except Exception:
                for dest in created:
                    dest.unlink()
                raise
    return {'name': root.name, 'entrypoint': 'skillctl', 'scope': 'offline case catalogue example'}


def local_file(root, name):
    if not isinstance(name, str):
        raise ValueError('expected relative file path')
    path = Path(name)
    if path.is_absolute() or '..' in path.parts or not path.parts:
        raise ValueError('expected package-relative path')
    file = root / path
    if any(p.is_symlink() for p in (file, *file.parents) if p.is_relative_to(root)) or not file.is_file():
        raise ValueError(f'expected regular package file: {name}')
    return file


def verify_offline(manifest, lock, store):
    specs = manifest['dependencies']
    pins = lock['dependencies']
    if not isinstance(specs, list) or not isinstance(pins, list):
        raise ValueError('dependencies must be arrays')
    declared = {item['name']: item['kind'] for item in specs}
    if len(declared) != len(specs) or len(pins) != len(specs) or {p['name'] for p in pins} != set(declared):
        raise ValueError('declared dependencies differ from locked inventory')
    for pin in pins:
        if declared[pin['name']] not in ('wheel', 'model', 'image', 'skill', 'other'):
            raise ValueError('unsupported offline artifact kind')
        if not isinstance(pin['version'], str) or not pin['version'].strip() or pin['version'] in ('latest', '*'):
            raise ValueError('offline artifact needs an immutable revision/version')
        if not re.fullmatch(r'[0-9a-f]{64}', pin['sha256']):
            raise ValueError('invalid artifact checksum')
        if store is None:
            raise ValueError('pass --artifacts DIR to verify offline dependencies')
        file = local_file(store, pin['file'])
        h = hashlib.sha256()
        with file.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                h.update(block)
        if h.hexdigest() != pin['sha256']:
            raise ValueError(f"offline artifact changed: {pin['name']}")
    return len(pins)


def audit(root, store=None):
    manifest = json.loads(local_file(root, 'manifest.yaml').read_bytes())
    lock = json.loads(local_file(root, 'skill.lock').read_bytes())
    if manifest['manifest_version'] != 1 or lock['format'] != 1:
        raise ValueError('unsupported manifest or lock format')
    if manifest['name'] != root.name or not NAME.fullmatch(root.name) or len(root.name) > 64:
        raise ValueError('invalid package name')
    if not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', manifest['version']) or lock['version'] != manifest['version']:
        raise ValueError('invalid or inconsistent version')
    local_file(root, manifest['entrypoint'])
    for path in ('.env.example', 'schemas/migration.schema.json'):
        local_file(root, path)
    if not REQUIRED <= set(manifest['capabilities']):
        raise ValueError('incomplete lifecycle declaration')
    verified = verify_offline(manifest, lock, store)
    if not isinstance(lock['files'], dict) or not lock['files']:
        raise ValueError('empty lock inventory')
    for name, expected in lock['files'].items():
        file = local_file(root, name)
        if hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError(f'locked resource changed: {name}')
    return {'verified': ['industrial-v1 metadata', 'entrypoint exists', 'locked resource bytes'],
            'scope': 'static only', 'locked_files': len(lock['files']), 'offline_artifacts': verified}
