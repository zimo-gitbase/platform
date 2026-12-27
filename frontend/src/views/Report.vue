<template>
  <div v-if="r">
    <PageHeader :crumb="t('report.crumb') + ' · ' + r.project.key" :title="t('report.title') + ' · ' + r.project.name"
      :sub="t('report.sub')">
      <el-button :loading="stdBusy" @click="downloadStandard"><el-icon><Document /></el-icon>{{ t('report.isoButton') }}</el-button>
      <el-button :loading="gateBusy" @click="checkGate"><el-icon><CircleCheck /></el-icon>{{ t('report.gateCheck') }}</el-button>
      <el-button type="warning" :loading="releaseBusy" @click="makeRelease"><el-icon><Promotion /></el-icon>{{ t('report.releaseJudge') }}</el-button>
      <el-button :loading="planLoading" @click="openPlan"><el-icon><MagicStick /></el-icon>{{ t('report.aiPlan') }}</el-button>
      <el-button @click="$router.push('/matrix/' + r.project.id)"><el-icon><Share /></el-icon>{{ t('report.matrix') }}</el-button>
      <el-button type="primary" @click="$router.push('/pipeline/' + r.project.id)"><el-icon><Promotion /></el-icon>{{ t('report.pipeline') }}</el-button>
    </PageHeader>

    <div v-if="r.flow_study" class="panel" style="margin-bottom:16px">
      <router-link :to="{path:'/flow-lab/'+r.project.id,query:{study:r.flow_study.id,tab:'matrix'}}">
        订单流程实验 #{{ r.flow_study.id }} · {{ r.flow_study.scenarios }} 个场景
        <span v-if="r.flow_study.experiment"> · 检出 {{ r.flow_study.experiment.detected }}/{{ r.flow_study.experiment.total }}
          · 漏检 {{ r.flow_study.experiment.missed }} · {{ r.flow_study.experiment.score === null ? '实验未完成' : '已完成' }}</span>
        · 查看故障矩阵 →
      </router-link>
      <p class="panel-note">隔离实验单独统计。下方报告只计入正式执行。</p>
    </div>
    <!-- 一眼看到结论 -->
    <div class="verdict" :class="health.tone">
      <div class="v-ico"><el-icon :size="20"><component :is="health.icon" /></el-icon></div>
      <div class="v-body">
        <div class="v-title">{{ health.title }}</div>
        <div class="v-desc">{{ health.desc }}</div>
        <div v-if="r.reviews?.total" class="v-desc">
          <router-link :to="'/behavior-review/' + r.project.id">
            行为证据复核 · 共 {{ r.reviews.total }} 个场景，{{ r.reviews.pending }} 个待复核，{{ r.reviews.superseded }} 个关联旧版需求
          </router-link>
          <span>　需求覆盖率仅统计已入库的需求与用例关联。</span>
        </div>
      </div>
    </div>

    <div class="grid grid-4 stagger">
      <div class="stat">
        <div class="stat-label">需求总数</div>
        <div class="stat-num">{{ r.counts.requirements }}</div>
        <div class="stat-foot">覆盖率 {{ Math.round(r.coverage.rate * 100) }}%</div>
      </div>
      <div class="stat">
        <div class="stat-label">用例总数</div>
        <div class="stat-num">{{ r.counts.testcases }}</div>
        <div class="stat-foot">接口 / UI / App</div>
      </div>
      <div class="stat" :class="passTone">
        <div class="stat-label">执行通过率</div>
        <div class="stat-num" :class="passTone">{{ Math.round(r.executions.pass_rate * 100) }}%</div>
        <div class="stat-foot">{{ r.executions.passed }} 通过 / {{ r.executions.failed }} 失败 · 共 {{ r.counts.executions }} 次</div>
      </div>
      <div class="stat" :class="{ danger: openDefects > 0 }">
        <div class="stat-label">BUG 总数</div>
        <div class="stat-num" :class="{ danger: openDefects > 0 }">{{ r.counts.defects }}</div>
        <div class="stat-foot">未关闭 {{ openDefects }} 个</div>
      </div>
    </div>

    <div class="cols">
      <!-- 锚点：效果基准缺口表的「编号」链接跳到 /report/:pid#defects，落在这里的缺陷分布 -->
      <div class="panel" id="defects">
        <div class="panel-head"><div class="left"><span class="panel-title">执行与覆盖</span><span class="section-sub">{{ t('report.defectsAnchorTip') }}</span></div></div>
        <div class="bars">
          <div class="barrow">
            <div class="blabel"><span>执行通过率</span><b>{{ Math.round(r.executions.pass_rate * 100) }}%</b></div>
            <div class="btrack"><div class="bfill ok" :style="{ width: Math.round(r.executions.pass_rate * 100) + '%' }"></div></div>
            <div class="bfoot">通过 {{ r.executions.passed }} · 失败 {{ r.executions.failed }} · 跳过 {{ r.executions.skipped ?? 0 }}</div>
          </div>
          <div class="barrow">
            <div class="blabel"><span>需求覆盖率</span><b>{{ Math.round(r.coverage.rate * 100) }}%</b></div>
            <div class="btrack"><div class="bfill brand" :style="{ width: Math.round(r.coverage.rate * 100) + '%' }"></div></div>
            <div class="bfoot">{{ r.coverage.covered }}/{{ r.coverage.requirements }} 条需求已挂用例</div>
          </div>
          <div class="barrow">
            <div class="blabel"><span>缺陷分布</span></div>
            <div class="defchips">
              <span v-for="(n, s) in r.defects_by_status" :key="s" class="dchip" :class="statusType(String(s))">
                {{ statusLabel(String(s)) }}<b>{{ n }}</b>
              </span>
              <span v-if="!Object.keys(r.defects_by_status).length" class="dim">暂无缺陷</span>
            </div>
            <div v-if="r.orphan_defects.length" class="bfoot err">
              孤儿 BUG（未关联需求）：
              <EntityRef
                v-for="d in r.orphan_defects"
                :key="d.id || d.code"
                type="defect"
                :id="d.id"
                :code="d.code"
                :title="d.title"
                compact
              />
            </div>
          </div>
        </div>
      </div>

      <div class="panel" v-if="r.trends">
        <div class="panel-head">
          <div class="left"><span class="panel-title">近 14 天趋势</span></div>
          <span class="section-sub">柱高 = 当天通过率</span>
        </div>
        <div class="trendwrap">
          <div v-for="d in r.trends.days" :key="d.date" class="trendcol"
               :title="d.date + '：执行 ' + d.total + '，通过 ' + d.passed + '，失败 ' + d.failed + '，新建 BUG ' + d.defects_created">
            <div class="trendnum" :class="{ zero: !d.total }">{{ d.total || '' }}</div>
            <div class="trendbarbox">
              <div class="trendbar" :class="{ empty: d.pass_rate === null, low: d.pass_rate !== null && d.pass_rate < 0.7 }"
                   :style="{ transform: 'scaleY(' + (d.pass_rate === null ? 0.02 : Math.max(0.02, d.pass_rate)) + ')' }"></div>
            </div>
            <div class="trendlabel">{{ d.date.slice(5) }}</div>
            <div class="trendrate" :class="{ zero: d.pass_rate === null }">{{ d.pass_rate === null ? '—' : Math.round(d.pass_rate * 100) + '%' }}</div>
          </div>
        </div>
        <div class="trendfoot">
          期间共执行 <b>{{ r.trends.days.reduce((a: number, d: any) => a + d.total, 0) }}</b> 次，新建 BUG
          <b>{{ r.trends.days.reduce((a: number, d: any) => a + d.defects_created, 0) }}</b> 个。
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:18px" v-if="r.flaky_cases && r.flaky_cases.length">
      <div class="panel-head">
        <div class="left"><span class="panel-title">Flaky 用例</span><span class="section-sub">同版本结果翻转，已隔离</span></div>
        <el-tag type="warning" size="small">{{ r.flaky_cases.length }} 个</el-tag>
      </div>
      <div class="callout warn" style="margin-bottom:12px">
        <el-icon class="ico"><WarningFilled /></el-icon>
        <span>同一用例在相同用例 / 代码版本下既通过又失败过，说明用例本身不稳定。这类用例仍照常执行、结果照实记录，但失败不再自动建 BUG，也不会被改判为通过；请优先排查等待、数据与环境依赖。</span>
      </div>
      <el-table :data="r.flaky_cases" size="small">
        <el-table-column label="用例" min-width="240">
          <template #default="s">
            <EntityRef type="testcase" :id="s.row.testcase_id || s.row.id" :code="s.row.code" :title="s.row.title" />
          </template>
        </el-table-column>
        <el-table-column label="通过" width="90"><template #default="s"><span class="num-ok">{{ s.row.passed }}</span></template></el-table-column>
        <el-table-column label="失败" width="90"><template #default="s"><span class="num-bad">{{ s.row.failed }}</span></template></el-table-column>
        <el-table-column label="翻转率" width="110"><template #default="s"><b>{{ Math.round(s.row.flip_rate * 100) }}%</b></template></el-table-column>
      </el-table>
    </div>

    <div class="panel" style="margin-top:18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">定时门禁</span><span class="section-sub">按间隔自动跑门禁，结论写入发布判断</span></div>
        <el-button size="small" :loading="schedBusy" @click="saveGateSchedule">保存</el-button>
      </div>
      <div class="row" style="gap:16px;flex-wrap:wrap">
        <el-switch v-model="gateSched.enabled" active-text="启用" />
        <span class="dim">间隔</span>
        <el-input-number v-model="gateSched.interval_hours" :min="1" :max="720" size="small" /> <span class="dim">小时</span>
        <span class="dim">覆盖门禁</span>
        <el-input-number v-model="gateSched.min_coverage" :min="0" :max="1" :step="0.05" :precision="2" size="small" />
        <span class="dim" v-if="gateSched.last_gate_at">上次：{{ fmtTime(gateSched.last_gate_at) }}</span>
      </div>
    </div>

    <div class="panel" style="margin-top:18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">任务 / 队列断言</span><span class="section-sub">积压、超时、消费是否跟上</span></div>
        <el-button size="small" @click="taskDlg = true">新增检查</el-button>
      </div>
      <el-table :data="taskChecks" size="small">
        <el-table-column prop="name" label="名称" min-width="150" />
        <el-table-column prop="kind" label="类型" width="120" />
        <el-table-column label="最近状态" width="110">
          <template #default="s"><el-tag size="small" :type="s.row.last_status === 'pass' ? 'success' : s.row.last_status === 'fail' ? 'danger' : s.row.last_status === 'error' ? 'warning' : 'info'">{{ s.row.last_status || '未运行' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="最近运行" width="160"><template #default="s">{{ fmtTime(s.row.last_run_at) || '—' }}</template></el-table-column>
        <el-table-column label="操作" width="140">
          <template #default="s">
            <el-button size="small" @click="runTask(s.row.id)">运行</el-button>
            <el-button size="small" text type="danger" @click="delTask(s.row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!taskChecks.length" class="dim" style="font-size:12.5px;padding:8px 0">还没有任务断言。示例：SQL 查 jobs 表里 pending 超过阈值的行，0 行才算通过；或 Redis 队列长度不超过 N。</div>
    </div>

    <el-dialog v-model="taskDlg" title="新增任务断言" width="640px">
      <el-form label-position="top">
        <el-form-item label="名称"><el-input v-model="taskForm.name" placeholder="如：订单队列积压" /></el-form-item>
        <el-form-item label="类型">
          <el-select v-model="taskForm.kind" style="width: 280px" @change="onKindChange">
            <el-option label="SQL 不应存在行" value="sql_absent" />
            <el-option label="Redis 队列长度" value="redis_len" />
            <el-option label="gRPC 健康检查" value="grpc_health" />
            <el-option label="RabbitMQ 队列深度" value="rabbit_depth" />
            <el-option label="Kafka 主题/连通性" value="kafka_topics" />
            <el-option label="SQS 队列深度" value="sqs_depth" />
            <el-option label="Celery 队列积压" value="celery_queue" />
            <el-option label="GraphQL 查询" value="graphql_query" />
            <el-option label="WebSocket 检查" value="ws_check" />
            <el-option label="Kafka 消费 lag" value="kafka_lag" />
            <el-option label="本地化键一致性" value="i18n_locale" />
          </el-select>
        </el-form-item>
        <el-form-item label="检查间隔（分钟）"><el-input-number v-model="taskForm.interval_minutes" :min="1" :max="1440" /></el-form-item>
        <el-form-item v-if="taskForm.kind === 'sql_absent'" label="SQL（只读，查出“不该存在”的行；0 行=通过）">
          <el-input v-model="taskForm.sql" type="textarea" :rows="3" placeholder="select * from jobs where status='pending' and created_at < now() - interval '15 minutes'" />
          <div class="dim" style="font-size:11.5px;margin-top:4px">使用项目配置的数据库（`项目 db_url`）或知识库构建时的数据库；只允许单条 SELECT。</div>
        </el-form-item>
        <template v-else-if="taskForm.kind === 'redis_len'">
          <el-form-item label="Redis 地址"><el-input v-model="taskForm.redis" placeholder="127.0.0.1:6379/0" /></el-form-item>
          <el-form-item label="队列名 / 最大长度"><div class="row"><el-input v-model="taskForm.queue" placeholder="jobs" style="width:200px" /><el-input-number v-model="taskForm.max" :min="0" /></div></el-form-item>
        </template>
        <el-form-item v-else label="协议配置（JSON，只读检查）">
          <el-input v-model="taskForm.proto" type="textarea" :rows="5"
                    :placeholder="protoPlaceholder(taskForm.kind)" />
          <div v-if="protoHint(taskForm.kind)" class="dim" style="font-size:11.5px;margin-top:4px">{{ protoHint(taskForm.kind) }}</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="taskDlg = false">取消</el-button>
        <el-button type="primary" :loading="taskBusy" @click="createTask">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="gateDlg" title="质量门禁" width="620px">
      <div v-if="gateData">
        <el-tag size="large" :type="gateData.passed ? 'success' : 'danger'">{{ gateData.passed ? '通过' : '未通过' }}</el-tag>
        <span class="chip" style="margin-left:8px">覆盖 {{ Math.round((gateData.coverage?.rate || 0) * 100) }}% / 门禁 {{ Math.round((gateData.coverage?.min || 0) * 100) }}%</span>
        <div class="sb-h" style="margin-top:12px">阻断项</div>
        <ul class="rellist"><li v-for="b in gateData.blockers" :key="b">{{ b }}</li><li v-if="!gateData.blockers.length" class="dim">无</li></ul>
        <div class="sb-h">提醒</div>
        <ul class="rellist"><li v-for="w in gateData.warnings" :key="w">{{ w }}</li><li v-if="!gateData.warnings.length" class="dim">无</li></ul>
      </div>
      <template #footer><el-button @click="gateDlg = false">关闭</el-button></template>
    </el-dialog>

    <el-dialog v-model="releaseDlg" title="发布判断" width="680px">
      <div v-if="releaseData">
        <div class="relhead">
          <el-tag size="large" :type="releaseData.verdict === 'go' ? 'success' : releaseData.verdict === 'block' ? 'danger' : 'warning'">
            {{ releaseData.verdict === 'go' ? '可发布' : releaseData.verdict === 'block' ? '阻断' : '需复核' }}
          </el-tag>
          <span class="chip">{{ releaseData.source === 'llm' ? '大模型摘要' : '规则判定' }}</span>
        </div>
        <div v-if="releaseData.summary" class="relsum">{{ releaseData.summary }}</div>
        <div class="sb-h" style="margin-top:14px">理由</div>
        <ul class="rellist"><li v-for="r in releaseData.reasons" :key="r">{{ r }}</li></ul>
        <div class="sb-h" style="margin-top:12px">证据</div>
        <div v-for="(e, i) in releaseData.evidence" :key="i" class="evev">
          <b>{{ e.type }}</b>
          <span>{{ JSON.stringify(e.detail) }}</span>
          <div v-if="e.refs?.length" class="dim">{{ e.refs.join('、') }}</div>
        </div>
      </div>
      <div v-else class="dim">还没有判断结果。</div>
      <template #footer><el-button @click="releaseDlg = false">关闭</el-button></template>
    </el-dialog>

    <el-dialog v-model="planDlg" title="AI 覆盖计划" width="720px">
      <div v-if="planData">
        <div class="row" style="margin-bottom:12px">
          <span class="chip">需求 {{ planData.total_requirements }}</span>
          <span class="chip">未覆盖 {{ planData.uncovered }}</span>
          <span class="chip">{{ planData.source === 'llm' ? '大模型 ' + (planData.model || '') : '规则回退' }}</span>
        </div>
        <div v-for="(p, i) in planData.plan" :key="p.code" class="planrow">
          <div class="planhead"><b>{{ p.code }}</b><span class="dim">{{ p.why }}</span></div>
          <div class="plancases">
            <span v-for="c in (p.cases || [])" :key="c.title" class="chip">{{ c.title }}<i v-if="c.priority"> · {{ c.priority }}</i></span>
          </div>
        </div>
      </div>
      <div v-if="planError" class="callout danger">{{ planError }}</div>
    </el-dialog>

    <div class="panel" style="margin-top:18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">最近执行结果</span></div>
        <span class="section-sub">带用例 / 代码版本与需求快照</span>
      </div>
      <el-table :data="r.recent_results" size="small">
        <el-table-column label="用例" min-width="220">
          <template #default="s">
            <EntityRef type="testcase" :id="s.row.testcase_id" :code="s.row.testcase_code" :title="s.row.testcase_title" />
          </template>
        </el-table-column>
        <el-table-column label="用例版本" width="90"><template #default="s"><span class="chip">v{{ s.row.testcase_version }}</span></template></el-table-column>
        <el-table-column label="代码版本" width="90"><template #default="s"><span class="chip">{{ s.row.code_version ? 'v' + s.row.code_version : '未生成' }}</span></template></el-table-column>
        <el-table-column label="结果" width="92"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
        <el-table-column label="执行与缺陷" min-width="128">
          <template #default="s">
            <span class="dim">#{{ s.row.result_id }}</span>
            <router-link v-if="s.row.defect" :to="'/defect/' + s.row.defect.id"> · {{ s.row.defect.code }}</router-link>
            <div v-if="s.row.reason" class="dim">{{ s.row.reason }}</div>
          </template>
        </el-table-column>
        <el-table-column label="关联需求（快照）" min-width="180">
          <template #default="s">
            <template v-if="s.row.requirement_refs?.length">
              <EntityRef
                v-for="q in s.row.requirement_refs"
                :key="q.code"
                type="requirement"
                :id="q.id"
                :code="q.code"
                :version="q.version"
                compact
              />
            </template>
            <span v-else class="dim">—</span>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="170"><template #default="s"><span class="dim">{{ fmtTime(s.row.created_at) }}</span></template></el-table-column>
      </el-table>
      <div v-if="!r.recent_results.length" class="empty"><div class="t">还没有执行记录</div><div class="d">到「测试计划」跑一次批量执行。</div></div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import { statusType, statusLabel, fmtTime } from '../status'
import PageHeader from '../components/PageHeader.vue'
import EntityRef from '../components/EntityRef.vue'
import { Share, Promotion, CircleCheck, WarningFilled, InfoFilled } from '@element-plus/icons-vue'

const r = ref<any>(null); const route = useRoute()
const openDefects = computed(() => {
  if (!r.value) return 0
  const closed = ['fixed', 'verified', 'closed']
  return Object.entries(r.value.defects_by_status || {}).filter(([s]) => !closed.includes(s)).reduce((a, [, n]: any) => a + n, 0)
})
const passTone = computed(() => {
  if (!r.value) return ''
  const p = r.value.executions.pass_rate
  return p >= 0.9 ? '' : p >= 0.7 ? 'warn' : 'danger'
})
const health = computed(() => {
  if (!r.value) return { tone: 'plain', icon: InfoFilled, title: '', desc: '' }
  const rate = r.value.executions.pass_rate
  const cov = r.value.coverage.rate
  if (r.value.counts.executions === 0) {
    return { tone: 'plain', icon: InfoFilled, title: '还没有执行数据', desc: '先去「测试计划」跑一次批量执行，报告才有可判断的依据。' }
  }
  if (r.value.executions.skipped === r.value.counts.executions) {
    return { tone:'warn', icon:InfoFilled, title:'本次统计没有有效执行', desc:'所有结果均为跳过，请检查执行环境和断言配置。' }
  }
  const pending = r.value.reviews?.pending || r.value.reviews?.superseded || r.value.executions.skipped
  if (rate >= 0.9 && openDefects.value === 0 && cov >= 0.8 && !pending) {
    return { tone: 'ok', icon: CircleCheck, title: '整体健康', desc: `通过率 ${Math.round(rate * 100)}%，需求覆盖 ${Math.round(cov * 100)}%，无未关闭缺陷。可以进入发布评审。` }
  }
  if (rate < 0.7 || openDefects.value > 0) {
    return { tone: 'bad', icon: WarningFilled, title: '需要处理后再判断', desc: `通过率 ${Math.round(rate * 100)}%，未关闭缺陷 ${openDefects.value} 个。先看下方失败用例与对应 BUG。` }
  }
  return { tone: 'warn', icon: InfoFilled, title: '有条件可用', desc: `通过率 ${Math.round(rate * 100)}%，需求覆盖 ${Math.round(cov * 100)}%。建议补齐覆盖缺口后再发布。` }
})
const planDlg = ref(false); const planLoading = ref(false)
const releaseBusy = ref(false); const releaseDlg = ref(false); const releaseData = ref<any>(null)
const gateBusy = ref(false); const gateDlg = ref(false); const gateData = ref<any>(null)
const stdBusy = ref(false)
async function downloadStandard() {
  stdBusy.value = true
  try {
    const r = await api.standardReport(Number(route.params.projectId))
    const blob = new Blob([r.markdown || ''], { type: 'text/markdown;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `ISO29119-${r.project?.key || 'project'}.md`
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e: any) { alert(e.message) } finally { stdBusy.value = false }
}
const gateSched = ref<any>({ enabled: false, interval_hours: 24, min_coverage: 0.8, last_gate_at: null })
const schedBusy = ref(false)
const taskChecks = ref<any[]>([]); const taskDlg = ref(false); const taskBusy = ref(false)
const taskForm = ref<any>({ name: '', kind: 'sql_absent', interval_minutes: 15, sql: '',
                           redis: '127.0.0.1:6379/0', queue: 'jobs', max: 0, proto: '' })
// 新协议类型的默认 config 模板（切换类型时填入 JSON 输入框，用户可改）
const protoDefaults: Record<string, string> = {
  graphql_query: '{"url":"http://127.0.0.1:4000/graphql","query":"{ __typename }","expect_json_path":""}',
  ws_check: '{"url":"ws://127.0.0.1:4000","send_text":"ping","expect_substring":"pong"}',
  kafka_lag: '{"bootstrap":"127.0.0.1:9092","group":"my-group","max_lag":0}',
  i18n_locale: '{"dir":"/path/to/locales","source":"zh","target":"en"}',
}
function protoPlaceholder(kind: string) {
  if (protoDefaults[kind]) return protoDefaults[kind]
  if (kind === 'grpc_health') return '{"target":"127.0.0.1:50051","service":""}'
  if (kind === 'rabbit_depth') return '{"host":"127.0.0.1","port":5672,"queue":"celery","max":10}'
  if (kind === 'kafka_topics') return '{"bootstrap":"127.0.0.1:9092","topics":["orders"]}'
  if (kind === 'sqs_depth') return '{"queue_url":"https://sqs.../q","region":"us-east-1","max":10}'
  if (kind === 'celery_queue') return '{"broker":"rabbitmq","host":"127.0.0.1","port":5672,"queue":"celery","max":10}'
  return '{}'
}
function protoHint(kind: string) {
  if (kind === 'graphql_query') return '字段：url（GraphQL endpoint）、query（查询串）、expect_json_path（可选，响应 JSON 断言路径，如 data.__typename；留空只要求返回无 errors）。'
  if (kind === 'ws_check') return '字段：url（ws:// 或 wss://）、send_text（建连后发送的文本，可留空）、expect_substring（须在回包中出现的子串）。'
  if (kind === 'kafka_lag') return '字段：bootstrap（Broker 地址）、group（消费组）、max_lag（允许的最大滞后条数，超过即失败）。'
  if (kind === 'i18n_locale') return '字段：dir（locale JSON 目录，含 zh.json/en.json）、source/target（语言码）；缺键或多键即失败，未翻译值单独列出。'
  return ''
}
function onKindChange(kind: string) {
  taskForm.value.proto = protoDefaults[kind] || ''
}
function fmtTime(s: string) { return s ? s.replace('T', ' ').slice(0, 16) : '' }
async function loadSchedule() {
  try { const r = await api.gateSchedule(Number(route.params.projectId)); gateSched.value = { ...gateSched.value, ...r } } catch { /* ignore */ }
}
async function saveGateSchedule() {
  schedBusy.value = true
  try {
    const r = await api.updateGateSchedule(Number(route.params.projectId), {
      enabled: gateSched.value.enabled, interval_hours: gateSched.value.interval_hours,
      min_coverage: gateSched.value.min_coverage,
    })
    gateSched.value = { ...gateSched.value, ...r }
  } catch (e: any) { alert(e.message) } finally { schedBusy.value = false }
}
function scrollToDefects() {
  document.getElementById('defects')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
async function loadTasks() {
  try { taskChecks.value = (await api.taskChecks(Number(route.params.projectId))).checks || [] } catch { taskChecks.value = [] }
}
async function createTask() {
  taskBusy.value = true
  try {
    let config: any = {}
    if (taskForm.value.kind === 'sql_absent') config = { sql: taskForm.value.sql }
    else if (taskForm.value.kind === 'redis_len') {
      const [hp, db] = taskForm.value.redis.split('/')
      const [host, port] = hp.split(':')
      config = { host: host || '127.0.0.1', port: Number(port || 6379), db: Number(db || 0),
                 queue: taskForm.value.queue, max: taskForm.value.max }
    } else {
      try { config = JSON.parse(taskForm.value.proto || '{}') }
      catch { throw new Error('协议配置必须是合法 JSON') }
    }
    await api.createTaskCheck(Number(route.params.projectId), { ...taskForm.value, config })
    taskDlg.value = false; await loadTasks()
  } catch (e: any) { alert(e.message) } finally { taskBusy.value = false }
}
async function runTask(id: number) {
  try { await api.runTaskCheck(id); await loadTasks() } catch (e: any) { alert(e.message) }
}
async function delTask(id: number) {
  try { await api.deleteTaskCheck(id); await loadTasks() } catch (e: any) { alert(e.message) }
}
async function checkGate() {
  gateBusy.value = true
  try { gateData.value = await api.gate(Number(route.params.projectId), 0.8); gateDlg.value = true }
  catch (e: any) { alert(e.message) } finally { gateBusy.value = false }
}
async function makeRelease() {
  releaseBusy.value = true
  try { releaseData.value = await api.releaseDecision(Number(route.params.projectId), { use_llm: true }); releaseDlg.value = true }
  catch (e: any) { alert(e.message) } finally { releaseBusy.value = false }
}; const planData = ref<any>(null); const planError = ref('')
async function openPlan() {
  planLoading.value = true; planError.value = ''
  try {
    planData.value = await api.aiCoveragePlan(Number(route.params.projectId), { limit: 10, create: false })
    planDlg.value = true
  } catch (e: any) { planError.value = e.message } finally { planLoading.value = false }
}
onMounted(async () => {
  r.value = await api.report(Number(route.params.projectId))
  await loadSchedule(); await loadTasks()
  // 从「效果基准」缺口表下钻过来时会带 #defects：数据渲染完再滚动到缺陷分布。
  // 报告页图表/表格是异步撑高的，一次滚动可能落在还很短页面上，因此补两次定位。
  if (route.hash === '#defects') {
    await nextTick()
    scrollToDefects()
    window.setTimeout(scrollToDefects, 300)
    window.setTimeout(scrollToDefects, 900)
  }
})
</script>

<style scoped>
.verdict {
  display: flex; align-items: center; gap: 14px; padding: 16px 18px; border-radius: var(--r-lg);
  background: var(--surface); box-shadow: var(--shadow-sm); margin-bottom: 18px;
}
.v-ico { width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center; flex-shrink: 0; }
.verdict.ok .v-ico { background: var(--ok-soft); color: var(--ok); }
.verdict.warn .v-ico { background: var(--warn-soft); color: var(--warn); }
.verdict.bad .v-ico { background: var(--danger-soft); color: var(--danger); }
.verdict.plain .v-ico { background: var(--surface-2); color: var(--ink-3); }
.v-title { font-size: 15px; font-weight: 650; letter-spacing: -.01em; }
.v-desc { font-size: 12.8px; color: var(--ink-2); margin-top: 2px; line-height: 1.6; }

#defects { scroll-margin-top: 66px; }
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: 18px; margin-top: 18px; align-items: start; }

.bars { display: flex; flex-direction: column; gap: 20px; }
.blabel { display: flex; justify-content: space-between; align-items: baseline; font-size: 13px; color: var(--ink-2); margin-bottom: 8px; }
.blabel b { font-size: 17px; font-weight: 650; color: var(--ink); font-variant-numeric: tabular-nums; }
.btrack { height: 9px; border-radius: 99px; background: var(--line-soft); overflow: hidden; }
.bfill { height: 100%; border-radius: 99px; transition: width .7s var(--ease-out); }
.bfill.ok { background: var(--ok); }
.bfill.brand { background: var(--brand); }
.bfoot { font-size: 11.5px; color: var(--ink-3); margin-top: 6px; }
.defchips { display: flex; flex-wrap: wrap; gap: 8px; }
.dchip {
  display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; border-radius: 99px;
  font-size: 12.5px; background: var(--surface-2); color: var(--ink-2);
}
.dchip b { font-size: 13px; font-weight: 700; }
.dchip.danger { background: var(--danger-soft); color: var(--danger-ink); }
.dchip.warning { background: var(--warn-soft); color: var(--warn-ink); }
.dchip.success { background: var(--ok-soft); color: var(--ok-ink); }
.dchip.info { background: var(--fill-2); color: var(--ink-2); }

.trendwrap { display: flex; gap: 6px; align-items: flex-end; padding-top: 4px; }
.trendcol { flex: 1; text-align: center; min-width: 0; }
.trendnum { font-size: 11px; color: var(--ink-2); height: 15px; font-variant-numeric: tabular-nums; }
.trendnum.zero { color: transparent; }
.trendbarbox { position: relative; height: 118px; border-bottom: 1px solid var(--line-soft); }
.trendbar {
  position: absolute; bottom: 0; left: 21%; width: 58%; height: 100%;
  background: var(--brand); border-radius: 5px 5px 0 0;
  transform-origin: bottom center; transform: scaleY(.02);
  transition: transform .6s var(--ease-out);
}
.trendbar.low { background: var(--danger); }
.trendbar.empty { background: rgba(120,120,128,.25); border-radius: 99px; }
.trendlabel { font-size: 10.5px; color: var(--ink-3); margin-top: 5px; }
.trendrate { font-size: 10.5px; color: var(--ok-ink); font-weight: 600; }
.trendrate.zero { color: var(--ink-4); font-weight: 400; }
.trendfoot { margin-top: 12px; font-size: 11.5px; color: var(--ink-3); }
.trendfoot b { color: var(--ink-2); }
.relhead { display: flex; align-items: center; gap: 10px; }
.relsum { margin-top: 10px; font-size: 13px; color: var(--ink-2); line-height: 1.7; }
.rellist { margin: 6px 0 0; padding-left: 18px; font-size: 13px; color: var(--ink-2); line-height: 1.8; }
.evev { font-size: 12px; color: var(--ink-2); padding: 4px 0; }
.evev b { color: var(--ink); margin-right: 8px; }
.planrow { padding: 10px 0; border-top: 1px solid var(--line-soft); }
.planrow:first-of-type { border-top: none; }
.planhead { display: flex; gap: 10px; align-items: baseline; font-size: 13px; }
.planhead b { color: var(--brand-ink); flex-shrink: 0; }
.plancases { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; }
.plancases .chip i { font-style: normal; color: var(--ink-3); }
.num-ok { color: var(--ok); font-weight: 600; }
.num-bad { color: var(--danger); font-weight: 600; }
</style>
