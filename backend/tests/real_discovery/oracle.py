"""An independent observation script for the frozen rollback product, NOT miner input."""
from __future__ import annotations

from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import requests


def observe(base):
    origin = urlsplit(base)
    if origin.scheme != 'http' or origin.hostname != '127.0.0.1' or origin.port is None or origin.path:
        raise ValueError('Only the private loopback server created by live.py may be tested.')
    observations = {}
    controls = []
    with requests.Session() as client:
        client.trust_env = False

        def call(method, path, code, data=None):
            res = client.request(method, base+path, json=data, timeout=12, allow_redirects=False)
            if res.status_code != code:
                raise AssertionError(f'{method} {path}: expected {code}, got {res.status_code}: {res.text[:300]}')
            return res.json()

        def record(key, actual, expected):
            if actual != expected:
                raise AssertionError(f'{key}: target behaviour changed. Expected {expected!r}, observed {actual!r}')
            observations[key] = actual

        def negative(method, path, template):
            body = call(method, path, 405)
            if not body.get('error'):
                raise AssertionError(f'No rejection reason for {method} {path}')
            controls.append({'method':method, 'route':template, 'status':405, 'error':body['error']})

        project = '/api/projects/'
        missing = [call('POST', project, 400, fields)['error'] for fields in ({'key':'NO_NAME'}, {'name':'NO_KEY'})]
        initial = call('GET', project, 200)['projects']
        pid = call('POST', project, 201, {'name':'独立判定','key':'ORACLE'})['id']
        record('project_fields', [missing, len(initial)], [['name 与 key 必填']*2, 0])
        root = f'/api/projects/{pid}'
        reqs = root+'/requirements/'
        cases = root+'/testcases/'
        mines = root+'/requirements/mine'
        role = root+'/repo-sources'

        absent = call('POST', reqs, 400, {})
        before = call('GET', reqs, 200)['requirements']
        first = call('POST', reqs, 201, {'title':'正文修订','content':'base-v1'})['id']
        record('requirement_title', [absent.get('error'), len(before)], ['title 必填', 0])

        def detail(rid):
            return call('GET', f'/api/requirements/{rid}/', 200)
        imported = call('POST', root+'/requirements/import', 201, {'title':'本地',
                        'content':'# 标题甲\n第一段\n\n## 标题乙\n第二段'})['created']
        record('split_document', [(r['title'], detail(r['id'])['versions'][0]['content']) for r in imported],
               [('标题甲', '标题甲\n第一段'), ('标题乙', '标题乙\n第二段')])

        linked = call('POST', cases, 201, {'title':'关联用例','requirement_id':first})['id']
        separate = call('POST', cases, 201, {'title':'其他用例'})['id']
        case = lambda cid: call('GET', f'/api/testcases/{cid}/', 200)
        tpath = root+'/traceability'
        matrix = call('GET', tpath, 200)
        # Recheck two cases linked to one requirement: coverage counts requirements, NOT cases.
        call('POST', cases, 201, {'title':'第二条关联','requirement_id':first})
        matrix2 = call('GET', tpath, 200)
        record('coverage', [matrix['coverage'],matrix2['coverage'],
               sorted((r['covered'],r['testcase_count']) for r in matrix2['rows'])],
               [{'requirements':3,'covered':1,'rate':1/3}]*2 + [[(False,0),(False,0),(True,2)]])

        before_status = [case(cid)['status'] for cid in (linked,separate)]
        event = call('POST', f'/api/requirements/{first}/upgrade', 200, {'content':'next-v2', 'auto_regen':False})
        final = detail(first)
        record('immutable_versions', [event['version'], sorted((r['version_no'],r['content']) for r in final['versions'])],
               [2, [(1,'base-v1'),(2,'next-v2')]])
        record('upgrade_impact', [before_status, [case(cid)['status'] for cid in (linked,separate)]],
               [['active','active'], ['needs_review','active']])

        reread = []
        for action in ('reject','approve'):
            call('POST', f'/api/testcases/{separate}/review', 200, {'action':action})
            reread.append(case(separate)['status'])
        record('case_review', reread, ['disabled','active'])
        negative('GET', f'/api/testcases/{separate}/review', '/api/testcases/{id}/review')

        grouping = call('POST', root+'/set-module', 200,
                        {'kind':'requirement','id':first,'module':'  销售 //  结算 / '})
        listing = call('GET', reqs, 200)['requirements']
        record('module_path', [grouping['module'], next(r['module'] for r in listing if r['id']==first)],
               ['销售/结算', '销售/结算'])
        negative('GET', root+'/set-module', '/api/projects/{id}/set-module')

        refused = call('POST', mines, 400, {})
        runs = call('GET', root+'/requirements/mining-runs', 200)['runs']
        record('missing_inputs', [refused['error'],len(runs)], ['请先配置至少一个代码仓库源或填写运行界面地址',0])
        negative('GET', mines, '/api/projects/{id}/requirements/mine')

        with TemporaryDirectory(prefix='empty-acceptance-source-') as blank:
            rejected = call('POST', role, 400, {'role':'mobile', 'local_path':blank})
            accepted = [call('POST', role, 201, {'role':which,'local_path':blank})['role']
                        for which in ('frontend','backend','fullstack')]
            record('source_roles', [rejected['error'],accepted],
                   ['role 必须是 frontend / backend / fullstack',['frontend','backend','fullstack']])
    return {'target_commit':'5b1156a5ba36269860fb74efc4876b89cb2560ec', 'reference_rules':observations,
            'valid_operation_pairs':{'/api/projects':{'GET':200,'POST':201}},
            'rejected_operations':controls, 'observed_on':'disposable target process, not visible to miner'}
