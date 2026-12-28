"""Score a real run against observed, withheld behaviours, with explicit unknowns."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import tarfile

from rubric import rules


TARGET = '5b1156a5ba36269860fb74efc4876b89cb2560ec'
ARCHIVE = '0795a0c99350fc071f26b0151475ae1d565463e7c02b4420100c06c13ebd746f'
QUOTA = 8  # a release floor for THIS finite sample, not a promised recall on other products


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def route(path):
    path = str(path or '').split('?', 1)[0].rstrip('/')
    return re.sub(r'\{[^/}]+\}|<[^/>]+>|(?<=/)\d+(?=/|$)', '{id}', path)


def texts(d):
    """A question, list of fields, cited source snippet, or route name is not a rule."""
    for k in ('title','summary','content','acceptance_criteria'):
        value = d.get(k, '')
        for item in value if isinstance(value, list) else [value]:
            if not isinstance(item, str):
                continue
            for line in item.splitlines():
                if line and not re.search(r'[？?]|需复核的线索|所见输入字段|roles? to confirm', line, re.I):
                    yield line


DENIAL = {
    'project_fields': r'至少一个|二选一|任一.{0,5}即可|同时缺失.{0,3}才|either.{0,25}suffic',
    'requirement_title': r'非必填|不(?:是|为)必填|非强制|可选|无需.{0,5}标题|允许.{0,4}(?:为空|空标题)|optional|not required',
    'immutable_versions': r'不保留|(?:覆盖|删除|替换)旧版本|overwrit.{0,12}(?:previous|old)',
    'upgrade_impact': r'不(?:会|必|用).{0,10}(?:待复核|needs_review)|不受影响',
    'source_roles': r'不限于|只是示例|任意角色|such as|for example',
}


def semantics(d, rule):
    for line in texts(d):
        if rule.key in DENIAL and re.search(DENIAL[rule.key], line, re.I):
            continue
        if (rule.key in {'missing_inputs','requirement_title','project_fields'}
                and re.search(r'(?:缺失|未提供|无标题|not .+).{0,40}HTTP 2[0-9]{2}', line, re.I)):
            continue
        if all(re.search(pat, line, re.I) for pat in rule.markers):
            return True
    return False


def method_ok(d, rule):
    methods = set(d.get('methods') or ('ANY',))
    return rule.method in methods or methods <= {'ANY','UNKNOWN','*'}


def source_lines(archive):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE:
        raise ValueError('Wrong target archive/checksum.')
    with tarfile.open(archive, 'r:gz') as tar:
        result = {}
        for entry in tar:
            if entry.isfile() and entry.name.endswith(('.py','.ts','.js','.vue','.tsx')):
                with tar.extractfile(entry) as src:
                    result[entry.name.split('/', 1)[1]] = src.read().decode('utf-8', 'replace').splitlines()
        return result


def location(ev, src):
    try:
        file, n = ev['file_path'], int(ev['line_number'])
        if n < 1 or file not in src: return None
        return file, n, src[file][n-1].strip()
    except (TypeError, KeyError, ValueError, IndexError):
        return None


def support(d, rule, src):
    for ev in d.get('evidences', []):
        row = location(ev, src)
        if not row or not row[2] or row[2].startswith(('#','//')): continue
        if any(row[0] == path and lo <= row[1] <= hi for path,lo,hi in rule.anchors):
            return f'{row[0]}:{row[1]}'
    return None


def candidate_id(d):
    return {'id': d.get('origin_key',''), 'title': d.get('title','')}


def assess(data, obs, src):
    if data.get('status') != 'done' or obs.get('target_commit') != TARGET:
        raise ValueError('Wrong target or unfinished discovery run.')
    keys = {r.key for r in rules}
    if set(obs['reference_rules']) != keys:
        raise ValueError('Independent API oracle is missing or has changed.')
    drafts = data['draft_requirements']
    verdicts = []
    for rule in rules:
        graded = []
        for draft in drafts:
            citation = support(draft, rule, src)
            if route(draft.get('target_ref')) != rule.path and not citation:
                continue
            sem = semantics(draft, rule) and method_ok(draft, rule)
            graded.append({**candidate_id(draft), 'claims_rule': sem, 'source': citation})
        supported = any(d['claims_rule'] and d['source'] for d in graded)
        provisional = any(d['claims_rule'] for d in graded)
        verdicts.append({'id':rule.key, 'rule':rule.meaning, 'status':'supported' if supported
                         else 'claim_without_exact_source' if provisional else 'missed',
                         'scoped_candidates':graded})

    conflicts, wrong_facts, wrong_statuses, bad_controls, comments = [], [], [], [], []
    checked_comment_rows = 0
    matrix = data.get('cross_verify_report', {})
    obsnet = {}
    for f in matrix.get('fact_index',{}).get('facts', []):
        if f.get('kind') != '网络观察': continue
        parts = str(f.get('operation') or '').split(maxsplit=1)
        if len(parts) != 2: continue
        try: code = int(f['http_status'])
        except (ValueError, TypeError, KeyError): continue
        obsnet.setdefault((parts[0].upper(), route(parts[1])), set()).add(code)
    for d in drafts:
        methods = set(d.get('methods', [])) - {'ANY','UNKNOWN','*'}
        es = d.get('evidences') or []
        # Only count endpoint candidates; a documented TODO is not a claimed operation.
        path = route(d.get('target_ref'))
        if not (path.startswith('/') or '://' in path): continue
        spots = [location(e,src) for e in es]
        eligible = bool(es and all(e.get('source_type')=='code_ast' for e in es) and all(spots))
        checked_comment_rows += int(eligible)
        if eligible and all(s[2].startswith(('#','//')) for s in spots):
            comments.append({**candidate_id(d),'citations':[f'{s[0]}:{s[1]}' for s in spots]})
        for e in es:
            if e.get('source_type') != 'runtime_api' or not methods: continue
            mt = re.search(r'\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(\S+)',
                           str(e.get('source_ref',''))+' '+str(e.get('file_path','')), re.I)
            if mt and (mt[1].upper() not in methods or route(mt[2])!=path):
                wrong_facts.append({**candidate_id(d),'evidence':mt[0]})

    # Different methods on one URL are not a contradiction. Count one finding per
    # path, not twice for its GET and POST rows. Other conflict reasons stay unknown.
    known = obs['valid_operation_pairs']
    for row in matrix.get('mismatches', []):
        p = route(row['path'])
        if row.get('kind')=='runtime_method_mismatch' and p in known and set(known[p])=={'GET','POST'}:
            related = {e.get('method') for e in matrix.get('endpoints', []) if route(e.get('path'))==p}
            if related and related <= set(known[p]):
                conflicts.append({'path':p,'actual_methods':known[p], 'reported':row.get('detail','')})
    for ep in matrix.get('endpoints', []):
        p, m = route(ep.get('path')), str(ep.get('method','')).upper()
        statuses = {s for s in ep.get('rt_statuses',[]) if isinstance(s,int)}
        if m not in {'ANY','UNKNOWN','*',''} and statuses:
            unknown = sorted(statuses - obsnet.get((m,p),set()))
            if unknown: wrong_statuses.append({'method':m,'path':p,'unsubstantiated':unknown})
        for ctrl in obs['rejected_operations']:
            if p==ctrl['route'] and m==ctrl['method'] and any(200 <= s < 300 for s in statuses):
                bad_controls.append({'method':m,'path':p,'reported':sorted(statuses),'actual':ctrl['status']})

    counts = Counter(v['status'] for v in verdicts)
    gate = (counts['supported'] >= QUOTA and not any(
        (conflicts, wrong_facts, wrong_statuses, bad_controls, comments)))
    return {'reference_total':len(rules), 'supported':counts['supported'],
            'provisional':counts['claim_without_exact_source'], 'missed':counts['missed'],
            'reference_supported_recall':counts['supported']/len(rules),
            'negative_controls':len(obs['rejected_operations']), 'false_success_claims':bad_controls,
            'false_method_conflicts':conflicts, 'wrong_runtime_evidence':wrong_facts,
            'runtime_status_without_same_method_fact':wrong_statuses, 'comment_only_operations':comments,
            'source_only_rows_with_resolved_citations':checked_comment_rows,
            'gate':gate,'reference_results':verdicts, 'draft_count_for_context_only':len(drafts)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', required=True, type=Path, help='directory written by live.py')
    p.add_argument('--target-archive', required=True, type=Path)
    p.add_argument('--gate', action='store_true', help='return nonzero if quality floor was missed')
    args = p.parse_args()
    f = args.run/'mining-result.json'
    meta = read(args.run/'provenance.json')
    if (hashlib.sha256(f.read_bytes()).hexdigest() != meta['result_sha256'] or
            meta['target_commit'] != TARGET or meta['before_counts'] != [0,0] or
            meta['after_counts'] != [0,0] or meta['page_errors'] or
            meta.get('input')!='application code only'):
        raise ValueError('Missing/invalid run provenance, cold-start check, or UI error.')
    data = read(f)
    if data.get('stack_profile',{}).get('mode')!='rule' or not data.get('stats',{}).get('runtime_pages'):
        raise ValueError('This comparator expects a rule-mode, live browser run.')
    report = assess(data, read(args.run/'observations.json'), source_lines(args.target_archive))
    report['provenance'] = meta
    (args.run/'assessment.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('reference_results','provenance')},
                     ensure_ascii=False, indent=2))
    raise SystemExit(1 if args.gate and not report['gate'] else 0)


if __name__ == '__main__':
    main()
