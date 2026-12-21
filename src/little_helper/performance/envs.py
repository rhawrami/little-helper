"""Prepare *trusted, already cached* binary wheels for offline feasibility.

This is intentionally not a general dependency resolver or a historical build sandbox.
uv's unpacked-cache layout is version-specific; other environments may be provisioned
by the user with ordinary hashed wheels/locks and supplied to the runner directly.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from .. import paths


def prepare_cached(recipe_path, output, cache, interpreters, anchor_id=None):
    recipe = json.loads(Path(recipe_path).read_text())
    if recipe.get('schema_version') != 1 or not recipe.get('environments'):
        raise ValueError('invalid preparation recipe')
    output = Path(output).absolute()
    cache = Path(cache)
    # Resolve every artifact before creating any directories; never modify the source cache.
    planned = []
    seen = set()
    for e in recipe['environments']:
        from .runner import safe_id
        eid = e['id']
        if not safe_id(eid) or eid in ('.', '..') or eid in seen:
            raise ValueError('unsafe or duplicate environment ID')
        seen.add(eid)
        exe = Path(interpreters[e['python_series']]).expanduser().absolute()
        series = subprocess.check_output([str(exe), '-I', '-B', '-c',
                                           'import sys; print("%d.%d" % sys.version_info[:2])'],
                                          text=True).strip()
        if series != e['python_series']:
            raise ValueError(f'{eid}: incorrect Python series {series}')
        wheels = []
        for distribution, wheel in e['wheels']:
            if not safe_id(distribution) or distribution in ('.', '..') or not safe_id(wheel) or wheel in ('.', '..'):
                raise ValueError('unsafe wheel cache identifier')
            source = cache / 'wheels-v6/pypi' / distribution / wheel
            if not source.is_dir():
                raise FileNotFoundError(f'cached artifact not available: {source}')
            records = list(source.glob('*.dist-info/RECORD'))
            if len(records) != 1:
                raise ValueError(f'expected one RECORD file in {source}')
            wheels.append((distribution, wheel, source, hashlib.sha256(records[0].read_bytes()).hexdigest()))
        planned.append((e, exe, wheels))
    if anchor_id is not None and anchor_id not in seen:
        raise ValueError('unknown anchor environment ID')
    output.mkdir(parents=True, exist_ok=False)
    entries = []
    for e, exe, wheels in planned:
        env = output / 'envs' / e['id']
        subprocess.run([str(exe), '-I', '-B', '-m', 'venv', '--without-pip', str(env)], check=True)
        local = env / 'bin/python'
        site = Path(subprocess.check_output([str(local), '-I', '-B', '-c',
                                            'import sysconfig; print(sysconfig.get_path("purelib"))'],
                                           text=True).strip())
        artifacts = []
        for name, wheel, source, record in wheels:
            shutil.copytree(source, site, dirs_exist_ok=True, symlinks=False)
            artifacts.append({'wheel_cache_name': wheel, 'distribution': name, 'record_sha256': record})
        version = subprocess.check_output([str(local), '-I', '-B', '-c',
                                          'import importlib.metadata,sys; print(importlib.metadata.version(sys.argv[1]))',
                                          e['project']], text=True).strip()
        if version != e['version']:
            raise ValueError(f'{e["id"]}: expected {e["version"]}, got {version}')
        entries.append({'id': e['id'], 'project': e['project'], 'version': version,
                        'python': str(local), 'artifacts': artifacts,
                        'provenance': 'existing trusted uv extracted wheel cache; no network fetch; shipped binary wheel'})
        print(f'{e["id"]}: prepared')
    if anchor_id is not None:
        anchor = next(e for e in entries if e['id'] == anchor_id)
        entries.append({**anchor, 'id': anchor_id + '-anchor-B'})
    manifest = output / 'environments.json'
    with manifest.open('x') as f:
        json.dump({'schema_version': 1, 'environments': entries}, f, indent=2)
        f.write('\n')
    return manifest


def add_prepare_parser(commands):
    p = commands.add_parser('prepare-cached', help='prepare trusted cached pilot wheels offline in a new directory')
    p.add_argument('--recipe', default=str(paths.config_dir() / 'benchmarks/pilot-environments.json'))
    p.add_argument('--output', required=True, help='new local directory (will not overwrite)')
    p.add_argument('--cache-dir', default=str(Path(os.environ.get('XDG_CACHE_HOME', Path.home()/'.cache'))/'uv'))
    p.add_argument('--python', action='append', required=True, metavar='SERIES=PATH',
                   help='exact local interpreter path, e.g. 3.10=/path/to/python')
    p.add_argument('--anchor', help='duplicate a release under a distinct A/A label')
    def command(args):
        mapping = dict(s.split('=', 1) for s in args.python)
        print(prepare_cached(args.recipe, args.output, args.cache_dir, mapping, args.anchor))
    p.set_defaults(fn=command)
