"""Tests of the reviewer, not of the miner. Never used as product performance evidence."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from assess import assess, route, semantics, support, TARGET
from rubric import rules


class JudgeTests(unittest.TestCase):
    def setUp(self):
        self.req_title = next(r for r in rules if r.key=='requirement_title')
        self.path = 'backend/apps/requirements_mgmt/views.py'
        self.src = {self.path:['pass']*60+['if not data.get("title"):','    return fail("title 必填")']}
        self.draft = {'origin_key':'x','methods':['POST'],'target_ref':'/api/projects/{n}/requirements/',
                      'title':'title 必填','evidences':[{'source_type':'code_ast','file_path':self.path,'line_number':62}]}
        self.observations = {'target_commit':TARGET,'reference_rules':{r.key:True for r in rules},
            'valid_operation_pairs':{'/api/projects':{'GET':200,'POST':201}},'rejected_operations':[]}

    def grade(self, draft, matrix=None):
        return assess({'status':'done','draft_requirements':[draft], 'cross_verify_report':matrix or {}},
                      self.observations, self.src)

    def test_rule_requires_assertion_scope_and_line(self):
        self.assertEqual(self.grade(self.draft)['supported'], 1)
        self.assertEqual(self.grade(dict(self.draft, methods=['GET']))['supported'], 0)
        self.assertEqual(route('/api/projects/42/requirements/?x=y'), self.req_title.path)
        self.draft['evidences'][0]['line_number'] = 4
        result = self.grade(self.draft)
        self.assertEqual((result['supported'],result['provisional']), (0,1))

    def test_not_keywords_or_unknowns(self):
        for title in ['GET /api/test', 'title 必填吗？','title 不是必填',
                      '未提供 title 但仍然 HTTP 201；文档说必填']:
            self.assertFalse(semantics({'title':title}, self.req_title), title)
        draft = dict(self.draft, title='新建需求', content='所见输入字段：title', open_questions=['title 必填'])
        self.assertFalse(semantics(draft,self.req_title))
        self.draft['evidences'][0]['snippet'] = 'title 必填'
        self.assertFalse(semantics(dict(self.draft, title='无已知规则'), self.req_title))

    def test_comment_claims_and_statuses_belong_to_one_operation(self):
        self.src[self.path][61] = '    # 仅为例子'
        self.assertFalse(support(self.draft, self.req_title, self.src))
        mx = {'endpoints':[{'path':'/api/projects','method':'POST','rt_statuses':[200]}],
              'fact_index':{'facts':[{'kind':'网络观察','operation':'GET /api/projects','http_status':200}]}}
        result = self.grade(self.draft,mx)
        self.assertEqual(len(result['comment_only_operations']),1)
        self.assertEqual(len(result['runtime_status_without_same_method_fact']),1)
        self.assertFalse(result['gate'])

    def test_concrete_negative_controls_only(self):
        self.observations['rejected_operations'] = [{'route':'/api/testcases/{id}/review','method':'GET','status':405}]
        mx = {'endpoints':[{'path':'/api/testcases/{id}/review','method':'GET','rt_statuses':[405]}]}
        self.assertFalse(self.grade(self.draft,mx)['false_success_claims'])
        mx['endpoints'][0]['rt_statuses'] = [200]
        self.assertEqual(len(self.grade(self.draft,mx)['false_success_claims']),1)
        self.observations['reference_rules'].pop('coverage')
        with self.assertRaises(ValueError):
            self.grade(self.draft,mx)


if __name__=='__main__':
    unittest.main()
