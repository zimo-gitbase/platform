"""Regression checks for observation semantics using two disposable loopback servers and actual Chromium.

These checks do not measure business coverage. See a separate empty-project run against the actual application.
Run after building runner/: PW_CHROMIUM_PATH=... python backend/tests/discovery_lab/runtime_observations.py
"""
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[3]


def check():
    calls = []
    foreign_calls = []
    loads = []
    class Foreign(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            foreign_calls.append(self.path)
            self.send_error(404)

    class Target(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def reply(self, status, content, kind):
            self.send_response(status)
            self.send_header('Content-Type', kind + '; charset=utf-8')
            self.end_headers()
            try: self.wfile.write(content.encode())
            except (BrokenPipeError, ConnectionResetError): pass
        def do_POST(self):
            calls.append(('POST',self.path))
            self.reply(204, '', 'text/plain')
        def do_GET(self):
            parsed = urlsplit(self.path)
            path = parsed.path
            calls.append(('GET',path))
            if path == '/':
                loads.append(1)
                # Every fresh source state is different. A no-op must compare the *live* before and after,
                # not a signature saved when the control was queued.
                self.reply(200, f"""<h1>Visit {len(loads)}</h1><main id="state">Ready</main>
                    <button role="tab" id="left">Inspect</button><button role="tab" id="right">Inspect</button>
                    <button role="tab" id="noop">No change</button><button role="tab" id="offline">Disconnected</button>
                    <a href="/next" onclick="fetch('/api/anchor-handler')">Next</a>
                    <a href="/missing">Missing</a><button id="unsampled">Custom button</button>
                    <script>
                    fetch('/api/bootstrap');
                    document.querySelector('#left').onclick = async e => {{
                      if (!e.isTrusted) return;
                      await fetch('/api/rows/42?cursor=private-value');
                      document.querySelector('#state').textContent = 'Selected';
                    }};
                    document.querySelector('#right').onclick = async e => {{
                      if (!e.isTrusted) return;
                      await fetch('/api/rows/43?cursor=other');
                    }};
                    document.querySelector('#offline').onclick = () => fetch('/api/disconnected').catch(()=>{{}});
                    fetch('/api/mutate',{{method:'POST'}}).catch(()=>{{}});
                    fetch('http://127.0.0.1:{foreign.server_port}/not-allowed').catch(()=>{{}});
                    </script>""", 'text/html')
            elif path == '/api/disconnected':
                self.close_connection=True
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
            elif path == '/missing':
                self.reply(404, 'No such document', 'text/plain')
            elif path == '/next':
                self.reply(200, '<h1>Next</h1><script>fetch("/api/details")</script>', 'text/html')
            else:
                self.reply(409 if path.endswith('/43') else 200, '{"count":1}', 'application/json')

    with TemporaryDirectory() as temp, ThreadingHTTPServer(('127.0.0.1', 0), Foreign) as foreign, \
         ThreadingHTTPServer(('127.0.0.1', 0), Target) as target:
        for server in (foreign, target):
            Thread(target=server.serve_forever, daemon=True).start()
        try:
            elements = ROOT/'backend/apps/elements'
            cfg = Path(temp)/'config.json'
            cfg.write_text(json.dumps(dict(start_url=f'http://127.0.0.1:{target.server_port}/',
                max_pages=15, max_depth=1, extract_js_source=(elements/'extract.js').read_text(),
                clickables_js_source=(elements/'clickables.js').read_text())))
            env = {k:v for k,v in os.environ.items() if k in ('PATH','HOME','TMPDIR','PW_CHROMIUM_PATH','PLAYWRIGHT_BROWSERS_PATH')}
            if shutil.which('chromium'): env.setdefault('PW_CHROMIUM_PATH',shutil.which('chromium'))
            proc=subprocess.run(['node', str(ROOT/'runner/dist/crawl.js'), str(cfg)], env=env, capture_output=True,
                                timeout=90, check=True, text=True)
            ev=[json.loads(line) for line in proc.stdout.splitlines() if line.startswith('{')]
            grouped=lambda flag:[row for row in ev if flag in row]
            net=grouped('__network__'); edges=grouped('__transition__'); denied=grouped('__blocked__')
            by_id={n['request_id']:n for n in net}
            assert len(net)==len(by_id)
            assert not foreign_calls and set(m for m,p in calls)=={'GET'}
            assert not any(p in {'/api/mutate','/api/anchor-handler'} for _,p in calls)
            assert {'write_not_allowed','outside_origin'} <= {d['reason'] for d in denied}
            assert not any(n['path'] in {'/api/mutate','/not-allowed'} for n in net)
            assert not any('private-value' in json.dumps(row) for row in [*net,*edges])
            assert len(edges)==5, [(e['action'],e.get('state_change')) for e in edges]
            assert len({e['action_id'] for e in edges})==len(edges)
            for e in edges:
                assert not e['rule_verified'] and e['assertion_result']=='not_checked'
                for a in e['apis']:
                    row=by_id[a['request_id']]
                    assert (row['action_id'],row['method'],row['path_template'],row['status'])==(
                        e['action_id'],a['method'],a['path_template'],a['status'])
                    assert row['association']=='time_window'
            assert all(n['association']=='page_observation' for n in net if n['path']=='/api/bootstrap')
            same_name=[e for e in edges if e['action']=='Inspect']
            assert len(same_name)==2 and all(e['action_kind']=='ui_click' for e in same_name)
            assert {(e['state_change'],e['apis'][0]['outcome']) for e in same_name}=={
                ('visible_state','response'),('none','http_error')}
            typed=[n for n in net if n['path_template']=='/api/rows/{int}']
            assert Counter(n['status'] for n in typed)=={200:1,409:1}
            assert all(n['query_keys']==['cursor'] and n['query_keys_complete'] for n in typed)
            no_change=next(e for e in edges if e['action']=='No change')
            assert no_change['from_sig']==no_change['to_sig'] and not no_change['dom_changed'] and not no_change['apis']
            route=next(e for e in edges if e['action']=='Next')
            assert route['action_kind']=='route_navigation' and route['state_change']=='route'
            assert [a['path'] for a in route['apis']]==['/api/details']
            failure=next(n for n in net if n['path']=='/api/disconnected')
            assert failure['outcome']=='transport_failure' and failure['status']==0 and not failure['response_keys']
            gaps=grouped('__runtime_gap__')
            assert any(g['reason']=='navigation_http_error' and g['status']==404 for g in gaps)
            assert not any(e['action']=='Missing' for e in edges)
            assert any(g['reason']=='control_not_exercised' and g['action_label']=='Custom button' for g in gaps)
            print('真实 Chromium 回归通过：同名动作、即时前态、真实点击/直接导航、空变化、HTTP 拒绝、传输失败、不可达页、只读边界。')
        finally:
            target.shutdown()
            foreign.shutdown()


if __name__ == '__main__':
    check()
