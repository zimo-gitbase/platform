"""Blind, loopback-only acceptance run. The oracle is NEVER part of the mining input."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
from datetime import datetime, timezone
import mimetypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from threading import Thread
import time
from wsgiref.simple_server import make_server

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'discovery_lab'))
import accept as ui  # real built application and actual controls, not mock responses

TARGET_COMMIT = '5b1156a5ba36269860fb74efc4876b89cb2560ec'
ARCHIVE_SHA256 = '0795a0c99350fc071f26b0151475ae1d565463e7c02b4420100c06c13ebd746f'


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def manifest(roots):
    """Fingerprint actual inputs/builds; revision labels alone cannot prove local contents."""
    digest = hashlib.sha256()
    for label, base in sorted(roots.items()):
        for p in sorted(base.rglob('*')):
            if not p.is_file() or '__pycache__' in p.parts or p.suffix in ('.pyc','.log'): continue
            digest.update((label+'/'+p.relative_to(base).as_posix()).encode()+b'\0')
            digest.update(hashlib.sha256(p.read_bytes()).digest())
    return digest.hexdigest()


def exported_source(archive, root):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError('The target archive does not match the frozen codeload snapshot.')
    with tarfile.open(archive, 'r:gz') as f:
        f.extractall(root, filter='data')
    return root / ('platform-' + TARGET_COMMIT)


def application_input(target, destination):
    # No test project database, historical PRD, README, fixture, acceptance probe, or answer key.
    def ignore(_, names):
        return {n for n in names if n in {'node_modules', 'dist', '__pycache__', 'tests',
            '__tests__', 'fixtures', 'docs'} or n.startswith('test_') or n.endswith(
                ('.md', '.pdf', '.docx', '.sqlite', '.spec.ts', '.test.ts', '.spec.js', '.test.js'))}
    for item in ('backend/apps', 'backend/config', 'frontend/src', 'runner/src'):
        shutil.copytree(target / item, destination / item, ignore=ignore)
    for item in ('backend/manage.py', 'backend/requirements.txt', 'frontend/package.json', 'runner/package.json'):
        shutil.copy2(target / item, destination / item)
    return destination


def serve_target(target, dist, scratch):
    # The target is an authenticated archive with no .env. Run the genuine app in a
    # separate interpreter/SQLite DB; mount its compiled site on the same origin.
    os.environ.update(DB_ENGINE='sqlite', SQLITE_PATH=str(scratch / 'target.sqlite'),
        DJANGO_SETTINGS_MODULE='config.settings', PLATFORM_AUTH_REQUIRED='0',
        PLATFORM_SKIP_DOTENV='1', DJANGO_DEBUG='false', PLATFORM_AUTOFIX='0')
    sys.path.insert(0, str(target / 'backend'))
    from django.core.wsgi import get_wsgi_application
    from django.core.management import call_command
    app = get_wsgi_application()
    call_command('migrate', interactive=False, verbosity=0)
    def dispatch(env, start):
        path = env['PATH_INFO']
        if path.startswith('/api/'):
            return app(env, start)
        asset = (dist / path.lstrip('/')).resolve()
        if not asset.is_relative_to(dist) or not asset.is_file():
            asset = dist / 'index.html'
        start('200 OK', [('Content-Type', mimetypes.guess_type(asset)[0] or 'application/octet-stream')])
        return [asset.read_bytes()]
    with make_server('127.0.0.1', 0, dispatch, ui.Threaded, ui.Quiet) as server:
        (scratch / 'port').write_text(str(server.server_port))
        server.serve_forever()


@contextmanager
def target_server(target, dist, scratch, log):
    scratch.mkdir()
    # In particular do not inherit account, model, database or service credentials.
    env = {k: os.environ[k] for k in ('PATH', 'LANG', 'HOME') if k in os.environ}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    with log.open('w') as out, subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), '_serve', str(target), str(dist), str(scratch)],
        env=env, stdout=out, stderr=subprocess.STDOUT) as proc:
        try:
            deadline = time.monotonic() + 45
            while not (scratch / 'port').exists():
                if proc.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f'Isolated target did not start; see {log}')
                time.sleep(.2)
            yield 'http://127.0.0.1:' + (scratch / 'port').read_text()
        finally:
            proc.terminate()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()


def mine(source, target_url, out, db, revision, dist):
    import requests
    from playwright.sync_api import sync_playwright
    repo = HERE.parents[2]
    snapshot = {'input_sha256':manifest({'input':source}),
                'target_dist_sha256':manifest({'web':dist}),
                'candidate_code_sha256':manifest({k:repo/k for k in ('backend/apps','backend/config','frontend/dist','runner/dist')})}
    target_project = requests.post(target_url + '/api/projects/', json={'name':'空项目','key':'BLIND'}, timeout=10)
    target_project.raise_for_status()
    pid = target_project.json()['id']
    target_entry = f'{target_url}/test-mgmt/{pid}/requirements'
    with make_server('127.0.0.1', 0, ui.platform(db), ui.Threaded, ui.Quiet) as server:
        base = f'http://127.0.0.1:{server.server_port}'
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw, pw.chromium.launch(executable_path=os.getenv('PW_CHROMIUM_PATH')) as browser:
                page = browser.new_page(viewport={'width':1440, 'height':900}, locale='zh-CN')
                page_errors = []
                page.on('pageerror', lambda error: page_errors.append(str(error)))
                preview = browser.new_page(locale='zh-CN')
                preview.goto(target_entry)
                preview.get_by_test_id('tm-dual-mining-btn').wait_for(timeout=25000)
                preview.close()
                root = ui.connect(page, base, 'blind', source)
                api = page.request
                def reqs(url):
                    r = api.get(url + '/requirements/')
                    if not r.ok: raise RuntimeError((url, r.status))
                    return len(r.json()['requirements'])
                target_root = target_url + f'/api/projects/{pid}'
                before = [reqs(root), reqs(target_root)]
                if before != [0, 0]: raise RuntimeError('Nonempty requirement DB before discovery.')
                page.locator('[data-testid=mining-runtime-url] input,input[data-testid=mining-runtime-url]').first.fill(target_entry)
                with page.expect_response(lambda r: r.url == root + '/requirements/mine' and r.request.method == 'POST') as posted:
                    page.get_by_test_id('mining-start-btn').click()
                if posted.value.status != 201: raise RuntimeError(posted.value.text())
                run_id = posted.value.json()['id']
                run_url = f'{base}/api/requirements/mining-runs/{run_id}'
                deadline = time.monotonic() + 270
                while time.monotonic() < deadline:
                    r = api.get(run_url, timeout=20000)
                    if not r.ok: raise RuntimeError(r.status)
                    data = r.json()
                    if data['status'] not in ('pending', 'running'): break
                    time.sleep(1)
                save(out / 'mining-result.json', data)
                if data['status'] == 'done':
                    # Ensure the real UI has settled, not just the backend job.
                    apply_button = page.get_by_test_id('mining-apply-btn')
                    apply_button.wait_for(state='visible', timeout=30000)
                    # Explicit preview then rapid switch checks async rendering
                    # cancellation when the preview component unmounts.
                    page.get_by_text('完整草稿', exact=False).first.click()
                    page.get_by_test_id('prd-reader').wait_for(state='visible', timeout=30000)
                    page.get_by_text('需求条目清单', exact=False).first.click()
                    page.wait_for_timeout(700)
                after = [reqs(root), reqs(target_root)]
                meta = {**snapshot, 'recorded_at':datetime.now(timezone.utc).isoformat(),
                    'candidate_revision': revision, 'target_commit': TARGET_COMMIT,
                    'input':'application code only', 'page_errors':page_errors,
                    'before_counts':before, 'after_counts':after, 'result_sha256':hashlib.sha256(
                            (out / 'mining-result.json').read_bytes()).hexdigest()}
                save(out / 'provenance.json', meta)
                if (data['status'] != 'done' or after != [0, 0] or page_errors
                        or data.get('stack_profile', {}).get('mode') != 'rule'
                        or not data.get('stats', {}).get('runtime_network')
                        or not data.get('stats', {}).get('runtime_pages')):
                    raise RuntimeError(f'Run integrity check failed. See {out}.')
        finally:
            server.shutdown()


def main():
    if len(sys.argv) == 5 and sys.argv[1] == '_serve':
        serve_target(*(Path(x).resolve() for x in sys.argv[2:]))
        return
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--target-archive', required=True, type=Path)
    p.add_argument('--target-dist', required=True, type=Path)
    p.add_argument('--out', required=True, type=Path)
    p.add_argument('--candidate-revision', required=True, help='Commit or explicitly named dirty build')
    p.add_argument('--phase', choices=('mine', 'oracle', 'both'), default='both')
    args = p.parse_args()
    out, dist = args.out.resolve(), args.target_dist.resolve()
    if not (dist / 'index.html').is_file(): p.error('Build the target frontend first.')
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='platform-real-acceptance-') as tmp:
        root = Path(tmp)
        target = exported_source(args.target_archive, root)
        if args.phase != 'oracle':
            source = application_input(target, root / 'input')
            db = root / 'candidate-db'
            db.mkdir()
            with target_server(target, dist, root / 'discovery-db', out / 'target-discovery.log') as base:
                mine(source, base, out, db, args.candidate_revision, dist)
        if args.phase != 'mine':
            # A completely different process/DB, AFTER mining: reference probes cannot be observed by the miner.
            from oracle import observe
            with target_server(target, dist, root / 'oracle-db', out / 'target-oracle.log') as base:
                save(out / 'observations.json', observe(base))


if __name__ == '__main__':
    main()
