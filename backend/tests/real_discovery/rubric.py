"""Held-out assessment set for 5b1156a, observed via oracle.py. Not a product module."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    key: str
    meaning: str
    method: str
    path: str
    markers: tuple[str, ...]   # all markers in a single asserted claim, not in the evidence text
    anchors: tuple[tuple[str, int, int], ...]  # any one operative span; strictly for this pinned source


P = '/api/projects/{id}'
R = 'backend/apps/requirements_mgmt/'
T = 'backend/apps/traceability/services.py'
V = R + 'views.py'
rules = (
    Rule('project_fields','新建项目时名称或标识任一缺失都会被拒绝','POST','/api/projects',
         (r'name|名称',r'\bkey\b|标识',r'必填|不可缺|不能为空|required|not .+(?:or|或).+(?:400|拒绝)'),
         (('backend/apps/projects/views.py',13,14),)),
    Rule('requirement_title','无标题不能新建需求','POST',P+'/requirements',
         (r'title|标题',r'必填|缺少|不能为空|required|not .+(?:400|拒绝)'),
         ((V,61,62),)),
    Rule('split_document','无模型时按 Markdown 标题拆成各自的需求并保留该段正文','POST',P+'/requirements/import',
         (r'markdown|标题|heading',r'拆|切分|separat|split',r'正文|原文|内容|bod(?:y|ies)|content'),
         ((R+'services.py',16,31),)),
    Rule('immutable_versions','升版后新版本递增，并保留此前版本内容','POST','/api/requirements/{id}/upgrade',
         (r'版本|version', r'升版|递增|新版本|increment|new version',r'保留.{0,12}(?:旧|历史|原)|不可变|并存|retain.{0,15}(?:old|previous)|immutable'),
         ((R+'services.py',86,94),)),
    Rule('upgrade_impact','需求升版会把关联的启用用例调整为待复核','POST','/api/requirements/{id}/upgrade',
         (r'升版|需求.{0,5}变[更动]|upgrad',r'关联|挂接|linked',r'用例|case',r'启用|active',r'待复核|needs_review|review required'),
         ((T,10,19),)),
    Rule('coverage','覆盖率按已关联用例的不同需求数/全部需求数计算，而不是用例数','GET',P+'/traceability',
         (r'覆盖|cover',r'总需求|全部需求|所有需求|需求总数|total requirements',r'有.{0,8}用例|关联.{0,8}用例|已覆盖需求|covered requirements',
          r'占比|除以|比例|率|/|divid|ratio'),
         ((T,129,143),)),
    Rule('case_review','评审拒绝会停用用例，批准会重新启用','POST','/api/testcases/{id}/review',
         (r'reject|拒绝|驳回',r'停用|禁用|disabled',r'批准|通过|approve',r'启用|active'),
         (('backend/apps/projects/loop.py',9,13),)),
    Rule('module_path','更改模块时折叠重复分隔符并去除多余空白，显示规范路径','POST',P+'/set-module',
         (r'模块|module',r'空白|空格|whitespace|trim',r'斜杠|分隔符|slash|separator',r'折叠|合并|去重|规范|collapse|normaliz'),
         (('backend/apps/core/module_views.py',13,17),)),
    Rule('missing_inputs','既无启用的代码源又没有运行地址时不能启动挖掘','POST',P+'/requirements/mine',
         (r'代码.{0,3}源|仓库源|has_sources|source',r'运行.{0,5}(?:地址|url)|runtime_url',
          r'至少.{0,6}(?:一个|一项)|拒绝|不能启动|not has_sources and not runtime_url.{0,20}400|must provide'),
         ((V,540,543),)),
    Rule('source_roles','新增仓库源仅接受 frontend、backend、fullstack 三种角色','POST',P+'/repo-sources',
         (r'frontend|前端',r'backend|后端',r'fullstack|全栈',r'必须|仅|只支持|不支持|not in|invalid|must be|only'),
         ((V,390,392),)),
)
