<template>
  <div>
    <PageHeader :crumb="t('wb.crumb')" :title="t('wb.title')"
      :sub="store.currentId ? t('wb.subWithProject') : t('wb.subNoProject')">
      <el-button @click="importDlg = true" :disabled="!store.currentId || !store.canWrite" :title="!store.canWrite ? '只读成员无写权限' : ''">
        <el-icon><Upload /></el-icon>{{ t('wb.importReq') }}
      </el-button>
      <el-button @click="openCaseDlg" :disabled="!store.currentId || !store.canWrite" :title="!store.canWrite ? '只读成员无写权限' : ''">
        <el-icon><Plus /></el-icon>{{ t('wb.newCase') }}
      </el-button>
      <el-button type="primary" @click="projDlg = true"><el-icon><Plus /></el-icon>{{ t('wb.newProject') }}</el-button>
    </PageHeader>

    <!-- 已有项目时正常展示工作台（无项目时由全局路由统一跳转至全屏 /onboarding） -->
    <div v-if="false" class="hero">
      <div class="hero-copy">
        <span class="eyebrow"><i></i>开始使用</span>
        <h2>还没有项目</h2>
        <p>项目是平台的数据边界：需求、用例、BUG、执行结果都挂在项目下。建一个项目，三步就能跑起来。</p>
        <div class="hero-actions">
          <el-button type="primary" size="large" @click="projDlg = true">
            <el-icon><Plus /></el-icon>创建第一个项目
          </el-button>
        </div>
        <ol class="hero-steps">
          <li><span class="n">1</span><div><b>建项目</b><em>填项目名与标识前缀，如 ORD</em></div></li>
          <li><span class="n">2</span><div><b>导需求</b><em>Word / PDF / Markdown 自动拆成条目</em></div></li>
          <li><span class="n">3</span><div><b>生成用例</b><em>需求或用例一键出代码，过静态门禁后落版</em></div></li>
        </ol>
      </div>

      <div class="hero-art" aria-hidden="true">
        <div class="glow"></div>
        <div class="mock">
          <div class="mock-bar"><i></i><i></i><i></i><span>质量看板</span></div>
          <div class="mock-body">
            <div class="mock-kpis">
              <div class="mk">
                <b>98.2<span>%</span></b><small>执行通过率</small>
                <div class="spark"><i v-for="(h, i) in [42, 58, 50, 72, 64, 84, 78, 96]" :key="i" :style="{ height: h + '%' }"></i></div>
              </div>
              <div class="mk alt">
                <b>5</b><small>安全引擎</small>
                <div class="mk-tags"><span>ZAP</span><span>Semgrep</span><span>+3</span></div>
              </div>
            </div>
            <div class="mock-rows">
              <div class="mr"><span class="dot ok"></span>登录主流程<em>通过</em></div>
              <div class="mr"><span class="dot ok"></span>订单创建校验<em>通过</em></div>
              <div class="mr"><span class="dot bad"></span>退款边界<em>已建 BUG</em></div>
            </div>
            <div class="mock-bars"><i v-for="(h, i) in [34, 52, 44, 66, 58, 78, 70, 88, 62, 74]" :key="i" :style="{ height: h + '%' }"></i></div>
          </div>
        </div>
        <div class="float-card c1"><span class="fc-dot"></span>回归通过 24/25</div>
        <div class="float-card c2"><b>3</b> 条待处理缺陷</div>
      </div>
    </div>

    <template v-else>
      <!-- 项目上下文 + 3D 全息质量指挥舱 -->
      <div class="projctx cockpit-banner-3d">
        <div class="pavatar">{{ (store.currentProject?.key || '?').slice(0, 1) }}</div>
        <div class="pmeta">
          <div class="pname">
            {{ store.currentProject?.name || '未选择项目' }}
            <span class="cockpit-tag">3D QUALITY COCKPIT</span>
          </div>
          <div class="pkey">项目标识 <span class="mono">{{ store.currentProject?.key || '—' }}</span> · 全链路自主测试闭环就绪</div>
        </div>
        <div class="pactions">
          <el-button size="small" type="primary" :disabled="!store.canWrite" @click="go('/pipeline/')"><el-icon><Promotion /></el-icon>一键全流程测试</el-button>
          <el-button size="small" @click="go('/report/')"><el-icon><DataAnalysis /></el-icon>{{ t('wb.report') }}</el-button>
          <el-button size="small" @click="go('/matrix/')"><el-icon><Share /></el-icon>{{ t('wb.matrix') }}</el-button>
        </div>
      </div>

      <!-- 3D 全链路 5 步闭环态势轨道：一眼看清当前项目每一步的数字与下一步动作 -->
      <div class="orbit-3d" v-if="report">
        <div class="orbit-node" :class="{ active: tab === 'req', done: report.counts.requirements > 0 }" @click="tab = 'req'">
          <div class="on-top"><span class="on-step">01</span><span class="on-badge">{{ report.counts.requirements }} 条</span></div>
          <div class="on-title">需求导入与拆解</div>
          <div class="on-sub">已覆盖 {{ report.coverage.covered }}/{{ report.coverage.requirements }} ({{ Math.round(report.coverage.rate * 100) }}%)</div>
          <button class="on-act" :disabled="!store.canWrite" @click.stop="store.canWrite && (importDlg = true)">+ 导入需求</button>
        </div>
        <div class="orbit-node" :class="{ done: report.counts.testcases > 0 }" @click="go('/discovery/')">
          <div class="on-top"><span class="on-step">02</span><span class="on-badge">探测</span></div>
          <div class="on-title">接口与多端元素发现</div>
          <div class="on-sub">OpenAPI / 源码 / 移动 / 桌面 PO</div>
          <button class="on-act" @click.stop="go('/elements/')">进入元素库 →</button>
        </div>
        <div class="orbit-node" :class="{ active: tab === 'case', done: report.counts.testcases > 0 }" @click="tab = 'case'">
          <div class="on-top"><span class="on-step">03</span><span class="on-badge">{{ report.counts.testcases }} 条</span></div>
          <div class="on-title">用例与数据断言设计</div>
          <div class="on-sub">接口 / UI / 移动 / 跨表不变量</div>
          <button class="on-act" :disabled="!store.canWrite" @click.stop="store.canWrite && openCaseDlg()">+ 新建用例</button>
        </div>
        <div class="orbit-node" :class="{ done: report.counts.executions > 0 }" @click="go('/plans/')">
          <div class="on-top"><span class="on-step">04</span><span class="on-badge">{{ report.counts.executions }} 次</span></div>
          <div class="on-title">计划执行与专项压测</div>
          <div class="on-sub">通过率 {{ Math.round(report.executions.pass_rate * 100) }}% · 含安全/性能/混沌</div>
          <button class="on-act" @click.stop="go('/plans/')">去执行计划 →</button>
        </div>
        <div class="orbit-node" :class="{ active: tab === 'bug', warn: openDefects > 0, done: report.counts.executions > 0 && openDefects === 0 }" @click="tab = 'bug'">
          <div class="on-top"><span class="on-step">05</span><span class="on-badge" :class="{ err: openDefects > 0 }">未关 {{ openDefects }}</span></div>
          <div class="on-title">失败归因与 ISO 门禁</div>
          <div class="on-sub">L2 自动归因 · 缺陷反哺闭环</div>
          <button class="on-act" @click.stop="go('/iso/')">ISO 29119 审计 →</button>
        </div>
      </div>

      <div class="grid grid-4 stagger" v-if="report">
        <div class="stat">
          <div class="stat-label">需求总数</div>
          <div class="stat-num">{{ report.counts.requirements }}</div>
          <div class="stat-foot">覆盖率 {{ Math.round(report.coverage.rate * 100) }}% · {{ report.coverage.covered }}/{{ report.coverage.requirements }} 已覆盖</div>
          <el-progress class="stat-spark" :percentage="Math.round(report.coverage.rate * 100)" :stroke-width="5" :show-text="false" color="var(--brand)" />
        </div>
        <div class="stat">
          <div class="stat-label">测试用例</div>
          <div class="stat-num">{{ report.counts.testcases }}</div>
          <div class="stat-foot">接口 / UI / App 三类</div>
        </div>
        <div class="stat" :class="passClass">
          <div class="stat-label">执行通过率</div>
          <div class="stat-num" :class="passClass">{{ Math.round(report.executions.pass_rate * 100) }}%</div>
          <div class="stat-foot">共执行 {{ report.counts.executions }} 次</div>
          <el-progress class="stat-spark" :percentage="Math.round(report.executions.pass_rate * 100)" :stroke-width="6" :show-text="false" :color="passColor" />
        </div>
        <div class="stat" :class="{ danger: openDefects > 0 }">
          <div class="stat-label">未关闭 BUG</div>
          <div class="stat-num" :class="{ danger: openDefects > 0 }">{{ openDefects }}</div>
          <div class="stat-foot">BUG 总数 {{ report.counts.defects }}</div>
        </div>
      </div>
      <div v-else class="grid grid-4">
        <div v-for="i in 4" :key="i" class="stat"><div class="skeleton" style="height:12px;width:64px"></div>
          <div class="skeleton" style="height:30px;width:88px;margin-top:10px"></div></div>
      </div>

      <div class="cols">
        <div class="col-main">
          <!-- 下一步：把「我该干什么」写在最显眼的地方 -->
          <div class="next card-lite" v-if="nextStep">
            <div class="next-ico"><el-icon :size="18"><Guide /></el-icon></div>
            <div class="next-body">
              <div class="next-title">下一步：{{ nextStep.title }}</div>
              <div class="next-desc">{{ nextStep.desc }}</div>
            </div>
            <el-button :type="nextStep.primary ? 'primary' : 'default'" @click="nextStep.action">
              {{ nextStep.cta }}<el-icon class="el-icon--right"><Right /></el-icon>
            </el-button>
          </div>

          <div class="panel">
            <div class="panel-head">
              <div class="left"><span class="panel-title">项目资产</span><span class="section-sub">{{ curName }} · 单击编号右侧抽屉速览，点 ↗ 进详情页</span></div>
              <div class="row">
                <el-input
                  v-model="assetQuery"
                  placeholder="快速过滤编号或标题…"
                  clearable
                  size="small"
                  style="width: 210px"
                />
                <el-checkbox v-if="tab === 'bug'" v-model="onlyOpenBugs" size="small">只看未关闭</el-checkbox>
              </div>
            </div>
            <el-tabs v-model="tab">
              <el-tab-pane :label="'需求 ' + (overview?.requirements.length ?? 0)" name="req">
                <el-table :data="pagedRequirements" size="small">
                  <el-table-column prop="code" label="编号" width="136">
                    <template #default="s">
                      <EntityRef type="requirement" :id="s.row.id" :code="s.row.code" :title="s.row.title" compact />
                    </template>
                  </el-table-column>
                  <el-table-column prop="title" label="标题" min-width="220" />
                  <el-table-column label="版本" width="72"><template #default="s"><span class="chip">v{{ s.row.current_version }}</span></template></el-table-column>
                  <el-table-column label="状态" width="104"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                  <el-table-column label="" width="86" align="right"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/requirement/' + s.row.id)">查看</el-button></template></el-table-column>
                </el-table>
                <div class="asset-pager" v-if="filteredRequirements.length > PAGE_SIZE">
                  <span class="pager-total">共 {{ filteredRequirements.length }} 条</span>
                  <el-pagination background layout="prev, pager, next" :total="filteredRequirements.length"
                                 :page-size="PAGE_SIZE" v-model:current-page="assetPage" />
                </div>
                <div v-if="!filteredRequirements.length" class="empty">
                  <div class="art"><el-icon :size="22"><Document /></el-icon></div>
                  <div class="t">还没有需求</div>
                  <div class="d">点右上角「导入需求」，或在「接口发现」批量生成。</div>
                </div>
              </el-tab-pane>
              <el-tab-pane :label="'用例 ' + (overview?.testcases.length ?? 0)" name="case">
                <el-table :data="pagedTestcases" size="small">
                  <el-table-column prop="code" label="编号" width="136">
                    <template #default="s">
                      <EntityRef type="testcase" :id="s.row.id" :code="s.row.code" :title="s.row.title" compact />
                    </template>
                  </el-table-column>
                  <el-table-column prop="title" label="标题" min-width="220" />
                  <el-table-column label="类型" width="76"><template #default="s"><span class="chip">{{ s.row.kind }}</span></template></el-table-column>
                  <el-table-column label="版本" width="72"><template #default="s"><span class="chip">v{{ s.row.current_version }}</span></template></el-table-column>
                  <el-table-column label="状态" width="104"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                  <el-table-column label="" width="86" align="right"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/testcase/' + s.row.id)">查看</el-button></template></el-table-column>
                </el-table>
                <div class="asset-pager" v-if="filteredTestcases.length > PAGE_SIZE">
                  <span class="pager-total">共 {{ filteredTestcases.length }} 条</span>
                  <el-pagination background layout="prev, pager, next" :total="filteredTestcases.length"
                                 :page-size="PAGE_SIZE" v-model:current-page="assetPage" />
                </div>
                <div v-if="!filteredTestcases.length" class="empty">
                  <div class="art"><el-icon :size="22"><Tickets /></el-icon></div>
                  <div class="t">还没有用例</div>
                  <div class="d">点右上角「新建用例」，或进需求详情页用「智能生成」。</div>
                </div>
              </el-tab-pane>
              <el-tab-pane :label="'BUG ' + (overview?.defects.length ?? 0)" name="bug">
                <el-table :data="pagedDefects" size="small">
                  <el-table-column prop="code" label="编号" width="136">
                    <template #default="s">
                      <EntityRef type="defect" :id="s.row.id" :code="s.row.code" :title="s.row.title" compact />
                    </template>
                  </el-table-column>
                  <el-table-column prop="title" label="标题" min-width="220" />
                  <el-table-column label="状态" width="104"><template #default="s"><el-tag size="small" :type="statusType(s.row.status)">{{ statusLabel(s.row.status) }}</el-tag></template></el-table-column>
                  <el-table-column label="" width="86" align="right"><template #default="s"><el-button size="small" text type="primary" @click="$router.push('/defect/' + s.row.id)">查看</el-button></template></el-table-column>
                </el-table>
                <div v-if="!overview?.defects.length" class="empty">
                  <div class="art"><el-icon :size="22"><CircleCheck /></el-icon></div>
                  <div class="t">暂无 BUG</div>
                  <div class="d">用例执行失败会自动生成并挂钩需求，不需要审批。</div>
                </div>
              </el-tab-pane>
            </el-tabs>
          </div>

          <div class="panel">
            <div class="panel-head">
              <div class="left"><span class="panel-title">全部项目</span><span class="section-sub">点「设为当前」切换，全站数据随之联动</span></div>
            </div>
            <el-alert v-if="store.projects.some(p => typeof p.can_delete !== 'boolean')" data-testid="project-delete-version-warning" type="warning" :closable="false" show-icon title="当前连接的后端未返回项目删除权限。请停止旧后端，拉取最新代码并重新启动；不会自行授予删除权限。" style="margin-bottom:10px" />
            <el-table :data="store.projects" size="default" style="width:100%">
              <el-table-column label="项目" min-width="230">
                <template #default="s">
                  <div class="projcell">
                    <span class="projavatar">{{ s.row.key.slice(0, 1) }}</span>
                    <div><div class="projname">{{ s.row.name }}</div><div class="projkey mono">{{ s.row.key }}</div></div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="需求" width="76" align="center"><template #default="s">{{ counts[s.row.id]?.requirements ?? '–' }}</template></el-table-column>
              <el-table-column label="用例" width="76" align="center"><template #default="s">{{ counts[s.row.id]?.testcases ?? '–' }}</template></el-table-column>
              <el-table-column label="BUG" width="76" align="center"><template #default="s">{{ counts[s.row.id]?.defects ?? '–' }}</template></el-table-column>
              <el-table-column label="状态" width="110" align="center">
                <template #default="s"><el-tag v-if="s.row.id === store.currentId" size="small" type="success">当前项目</el-tag><span v-else class="dim">—</span></template>
              </el-table-column>
              <el-table-column label="操作" width="235" align="right">
                <template #default="s">
                  <el-button size="small" plain :disabled="s.row.id === store.currentId" @click="store.select(s.row.id)">设为当前</el-button>
                  <el-button size="small" text type="primary" @click="$router.push('/report/' + s.row.id)">报告</el-button>
                  <el-tooltip :content="s.row.can_delete === false ? '仅项目所有者或系统超级管理员可以删除' : '当前后端未返回删除权限，请拉取最新代码并重启后端'" :disabled="s.row.can_delete === true" placement="top">
                    <span>
                      <el-button size="small" text type="danger" :disabled="s.row.can_delete !== true" :data-testid="'project-delete-'+s.row.id" @click="openDeleteProject(s.row)">删除</el-button>
                    </span>
                  </el-tooltip>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>

        <div class="col-side">
          <div class="panel">
            <div class="panel-head"><div class="left"><span class="panel-title">快捷入口</span></div></div>
            <div class="quick">
              <button class="qitem" @click="go('/pipeline/')">
                <span class="qico brand"><el-icon><Promotion /></el-icon></span>
                <span class="qtext"><b>全流程测试</b><i>八个阶段一键跑完</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
              <button class="qitem" @click="go('/discovery/')">
                <span class="qico"><el-icon><Connection /></el-icon></span>
                <span class="qtext"><b>接口发现</b><i>OpenAPI / 源码 / Postman</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
              <button class="qitem" @click="go('/plans/')">
                <span class="qico"><el-icon><Tickets /></el-icon></span>
                <span class="qtext"><b>测试计划</b><i>批量执行与定时回归</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
              <button class="qitem" @click="go('/security/')">
                <span class="qico"><el-icon><Lock /></el-icon></span>
                <span class="qtext"><b>安全扫描</b><i>五个引擎 + 基线比对</i></span>
                <el-icon class="qgo"><Right /></el-icon>
              </button>
            </div>
          </div>

          <div class="panel" v-if="report">
            <div class="panel-head">
              <div class="left"><span class="panel-title">最近执行</span></div>
              <span class="section-sub">最新 {{ report.recent_results.length }} 条</span>
            </div>
            <div v-for="x in report.recent_results" :key="x.result_id" class="recent">
              <span class="rdot" :class="x.status"></span>
              <div class="rmain">
                <EntityRef type="testcase" :id="x.testcase_id" :code="x.testcase_code" compact />
                <span class="rtitle">{{ x.testcase_title }}</span>
              </div>
              <el-tag size="small" :type="statusType(x.status)">{{ statusLabel(x.status) }}</el-tag>
            </div>
            <div v-if="!report.recent_results.length" class="empty" style="padding:26px 10px">
              <div class="t">还没有执行记录</div>
              <div class="d">到「测试计划」或「全流程测试」跑一次。</div>
            </div>
          </div>
        </div>
      </div>
    </template>

    <el-dialog v-model="deleteDlg" title="删除项目" width="560px"
      :close-on-click-modal="false" :close-on-press-escape="!deleteBusy && !deleteStopBusy" :show-close="!deleteBusy && !deleteStopBusy" destroy-on-close>
      <div v-loading="deleteLoading" data-testid="project-delete-dialog">
        <el-alert type="error" :closable="false" show-icon title="软删除：隐藏该项目及全部关联数据，保留数据库历史。" />
        <p v-if="deleteTarget"><b>{{deleteImpact?.project?.name ?? deleteTarget.name}}</b> · <code>{{deleteImpact?.project?.key ?? deleteTarget.key}}</code></p>
        <p class="dim">项目、需求与历史版本、用例、缺陷、执行及配置都将从正常页面与调度中移除；数据库记录仍保留。不删除 GitHub 仓库、本地源码、被测数据库或外部服务数据。</p>
        <el-alert v-if="deleteError" :title="deleteError" type="error" :closable="false" data-testid="project-delete-error" />
        <template v-if="deleteImpact">
          <div class="delete-impact-grid" data-testid="project-delete-impact">
            <div v-for="item in deleteImpact.impact" :key="item.label" class="delete-impact-row"><span>{{item.label}}</span><b>{{item.count}}</b></div>
          </div>
          <p>共 {{deleteImpact.total_records}} 条数据库记录将被隐藏并保留。</p>
          <el-alert v-for="msg in deleteImpact.blockers" :key="msg" :title="msg" type="warning" :closable="false" />
          <el-button v-if="deleteImpact.can_stop" type="warning" :loading="deleteStopBusy" :disabled="deleteBusy || deleteLoading || !deleteImpact.stop_confirmation" data-testid="project-stop-tasks" @click="confirmStopProjectTasks">终止任务</el-button>
          <div v-if="stopResults.length" data-testid="project-stop-results" class="delete-impact-grid">
            <div v-for="(item,i) in stopResults" :key="i" class="delete-impact-row"><span>{{item.label}} · {{item.count}}</span><b>{{item.status==='closed'?'已关闭':item.status==='stop_unverified'?'无法核实':'已提交停止请求'}}</b></div>
          </div>
          <p v-if="stopResults.length && deleteReady" class="dim">停止检查已通过。现在可以独立确认删除项目。</p>
          <el-alert v-if="deleteImpact.runtime_check==='unavailable'" title="Runner 当前不可核对；请确认已停止该项目的浏览器与预览，或明确接受无法核实其状态。" type="warning" :closable="false" />
          <el-checkbox v-model="deleteStopped" class="delete-confirm-check" :disabled="deleteBusy || deleteStopBusy || !deleteReady" data-testid="project-delete-stopped">我确认隐藏项目「{{deleteImpact.project?.name ?? deleteTarget?.name}}」及其全部关联数据，保留数据库历史；如 Runner 不可达，我接受无法核实其状态。</el-checkbox>
          <p v-if="deleteDisabledReason" class="dim" role="status" data-testid="project-delete-disabled-reason">{{deleteDisabledReason}}</p>
        </template>
        <el-button v-if="!deleteLoading && (!deleteReady || deleteError)" size="small" :disabled="deleteBusy || deleteStopBusy" @click="previewDeleteProject">重新检查</el-button>
      </div>
      <template #footer>
        <el-button :disabled="deleteBusy || deleteStopBusy" @click="deleteDlg=false">取消</el-button>
        <el-button type="danger" :loading="deleteBusy"
          :disabled="!!deleteDisabledReason"
          data-testid="project-delete-confirm" @click="confirmDeleteProject">确认软删除项目</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="projDlg" title="新建项目" width="460px">
      <el-form label-position="top">
        <el-form-item label="项目名"><el-input v-model="pName" placeholder="如：订单系统" /></el-form-item>
        <el-form-item label="项目标识"><el-input v-model="pKey" placeholder="如：ORD（用例/BUG 编号前缀）" /></el-form-item>
      </el-form>
      <div v-if="pMsg" :class="{ err: pErr }">{{ pMsg }}</div>
      <template #footer><el-button @click="projDlg = false">取消</el-button><el-button type="primary" @click="createProject">创建并设为当前</el-button></template>
    </el-dialog>

    <el-dialog v-model="caseDlg" title="新建测试用例" width="500px">
      <el-form label-position="top">
        <el-form-item label="所属项目"><el-input :model-value="curName" disabled /></el-form-item>
        <el-form-item label="用例标题"><el-input v-model="cTitle" placeholder="如：健康检查接口" /></el-form-item>
        <el-form-item label="类型">
          <el-select v-model="cKind" style="width:100%">
            <el-option label="接口" value="api" /><el-option label="UI" value="ui" /><el-option label="App" value="app" />
          </el-select>
        </el-form-item>
        <el-form-item label="关联需求">
          <el-select v-model="cReq" clearable placeholder="可不选" style="width:100%">
            <el-option v-for="r in overview?.requirements || []" :key="r.id" :label="r.code + ' ' + r.title" :value="r.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <div v-if="cMsg" :class="{ err: cErr }">{{ cMsg }}</div>
      <template #footer><el-button @click="caseDlg = false">取消</el-button><el-button type="primary" @click="createCase">创建用例</el-button></template>
    </el-dialog>

    <el-dialog v-model="importDlg" title="导入需求文档" width="640px">
      <p class="dim" style="margin-top:0;line-height:1.7">Markdown 按标题自动拆分：每个 # 标题是一条需求。导入到当前项目「{{ curName }}」。</p>
      <el-input v-model="doc" type="textarea" :rows="9" placeholder="# 需求一&#10;内容...&#10;# 需求二&#10;内容..." />
      <div class="filezone">
        <el-icon><UploadFilled /></el-icon>
        <div>
          <div class="ft">或上传文件</div>
          <div class="fd">支持 .md / .txt / .docx / .pdf，同样会语义拆分</div>
        </div>
        <input type="file" accept=".md,.txt,.docx,.pdf" @change="onFilePick" />
        <el-button size="small" :disabled="!fileObj" @click="importFile">上传并导入</el-button>
      </div>
      <div v-if="iMsg" :class="{ err: iErr }" style="margin-top:8px">{{ iMsg }}</div>
      <template #footer><el-button @click="importDlg = false">取消</el-button><el-button type="primary" @click="importDoc">解析并导入</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { forgetDeletedProjectNavigation } from '../navigation'
import { api } from '../api'
import { usePlatformStore } from '../store'
import { statusType, statusLabel } from '../status'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import EntityRef from '../components/EntityRef.vue'
import { Upload, Plus, Right, Document, Tickets, CircleCheck, Connection, Lock, Promotion, Guide, FolderOpened, DataAnalysis, Share, UploadFilled } from '@element-plus/icons-vue'

const store = usePlatformStore(); const router = useRouter()
const overview = ref<any>(null); const report = ref<any>(null)
const counts = ref<Record<number, any>>({}); const tab = ref('req')
const assetQuery = ref('')
const onlyOpenBugs = ref(false)
const PAGE_SIZE = 30
const assetPage = ref(1)
const filteredRequirements = computed(() => {
  const list = overview.value?.requirements || []
  const q = assetQuery.value.trim().toLowerCase()
  return q ? list.filter((x: any) => (x.code + ' ' + x.title).toLowerCase().includes(q)) : list
})
const filteredTestcases = computed(() => {
  const list = overview.value?.testcases || []
  const q = assetQuery.value.trim().toLowerCase()
  return q ? list.filter((x: any) => (x.code + ' ' + x.title).toLowerCase().includes(q)) : list
})
const filteredDefects = computed(() => {
  let list = overview.value?.defects || []
  if (onlyOpenBugs.value) {
    list = list.filter((x: any) => !['fixed', 'verified', 'closed'].includes(x.status))
  }
  const q = assetQuery.value.trim().toLowerCase()
  return q ? list.filter((x: any) => (x.code + ' ' + x.title).toLowerCase().includes(q)) : list
})
const pageSlice = (list: any[]) => list.slice((assetPage.value - 1) * PAGE_SIZE, assetPage.value * PAGE_SIZE)
const pagedRequirements = computed(() => pageSlice(filteredRequirements.value))
const pagedTestcases = computed(() => pageSlice(filteredTestcases.value))
const pagedDefects = computed(() => pageSlice(filteredDefects.value))
watch([assetQuery, onlyOpenBugs, tab], () => { assetPage.value = 1 })
const projDlg = ref(false); const caseDlg = ref(false); const importDlg = ref(false)
const deleteDlg=ref(false),deleteTarget=ref<any>(null),deleteImpact=ref<any>(null)
const deleteLoading=ref(false),deleteBusy=ref(false),deleteStopped=ref(false),deleteError=ref('')
const deleteStopBusy=ref(false),stopResults=ref<any[]>([])
// Use the exact key from the server's signed preview, never re-type/normalise
// a legacy identifier. The separately checked acknowledgement and explicit
// final click are both required; the backend still validates the exact key,
// actor, project ID, task state and signed inventory.
const deleteReady=computed(()=>{
  const p=deleteImpact.value?.project
  return !!(deleteTarget.value && p && p.id===deleteTarget.value.id &&
    typeof p.key==='string' && typeof deleteImpact.value.confirmation==='string' &&
    deleteImpact.value.confirmation && Array.isArray(deleteImpact.value.blockers) &&
    deleteImpact.value.blockers.length===0)
})
const deleteDisabledReason=computed(()=>{
  if(deleteBusy.value)return '正在确认软删除，请稍候。'
  if(deleteStopBusy.value||deleteLoading.value)return '正在检查任务和项目数据，请稍候。'
  if(!deleteReady.value)return '请先停止任务并重新检查，取得最新删除确认。'
  if(!deleteStopped.value)return '请勾选上方的项目删除确认，再点击确认软删除项目。'
  return ''
})

async function confirmStopProjectTasks(){
  if(deleteStopBusy.value||deleteBusy.value||!deleteTarget.value||!deleteImpact.value?.stop_confirmation)return
  const id=deleteTarget.value.id,proof=deleteImpact.value.stop_confirmation
  try{
    await ElMessageBox.confirm('确认向此项目可终止任务提交停止请求，并关闭已核对的浏览器与源码预览？本操作不会删除项目或外部数据。待停止检查通过后，再单独确认删除。','终止项目任务',{type:'warning',confirmButtonText:'同意终止',cancelButtonText:'取消'})
  }catch{return}
  if(deleteTarget.value?.id!==id||!deleteDlg.value)return
  deleteStopBusy.value=true;deleteError.value=''
  try{
    const r=await api.stopProjectTasks(id,proof)
    deleteImpact.value=r;stopResults.value=r.stop_results||[];deleteStopped.value=false
    if(!deleteReady.value)ElMessage.warning('仍有任务或会话未确认停止，请重新检查')
    else ElMessage.success('停止检查已通过，可以继续确认软删除')
  }catch(e:any){deleteError.value=e?.message||'无法终止任务，请重新检查'}
  finally{deleteStopBusy.value=false}
}

let deleteEpoch=0
async function previewDeleteProject(){
  if(!deleteTarget.value||deleteBusy.value||deleteStopBusy.value)return
  const id=deleteTarget.value.id,n=++deleteEpoch
  deleteLoading.value=true;deleteError.value='';deleteImpact.value=null;deleteStopped.value=false
  try{const result=await api.projectDeletePreview(id);if(n===deleteEpoch&&deleteDlg.value)deleteImpact.value=result}
  catch(e:any){if(n===deleteEpoch&&deleteDlg.value)deleteError.value=e?.message||'无法预览删除范围'}
  finally{if(n===deleteEpoch)deleteLoading.value=false}
}
function openDeleteProject(row:any){
  if(row.can_delete!==true)return
  deleteTarget.value={id:row.id,name:row.name,key:row.key}
  stopResults.value=[]
  deleteDlg.value=true
  void previewDeleteProject()
}
async function confirmDeleteProject(){
  if(deleteDisabledReason.value)return
  const id=deleteTarget.value.id
  deleteBusy.value=true;deleteError.value=''
  try{
    const result=await api.deleteProject(id,{confirmation:deleteImpact.value.confirmation,confirm_key:deleteImpact.value.project.key,confirm:true,runtime_stopped:true})
    if(!result.ok||result.deleted_project_id!==id)throw new Error('未获得删除成功确认')
    store.removeDeletedProject(id);forgetDeletedProjectNavigation(id);delete counts.value[id]
    deleteDlg.value=false
    ElMessage.success('项目已软删除，历史数据保留')
    try{await store.loadProjects()}catch{/* 保留已确认的删除结果，项目列表错误在全局显示 */}
    if(store.projectsLoaded&&!store.projects.length)router.replace('/onboarding')
  }catch(e:any){deleteError.value=e?.message||'项目删除失败';deleteImpact.value={...deleteImpact.value,confirmation:null}}
  finally{deleteBusy.value=false}
}

const pName = ref(''); const pKey = ref(''); const pMsg = ref(''); const pErr = ref(false)
const cTitle = ref(''); const cKind = ref('api'); const cReq = ref<any>(null); const cMsg = ref(''); const cErr = ref(false)
const doc = ref(''); const iMsg = ref(''); const iErr = ref(false)

const curName = computed(() => store.currentProject ? store.currentProject.key + ' · ' + store.currentProject.name : '未选择项目')
const openDefects = computed(() => {
  if (!report.value) return 0
  const closed = ['fixed', 'verified', 'closed']
  return Object.entries(report.value.defects_by_status || {})
    .filter(([s]) => !closed.includes(s)).reduce((a, [, n]: any) => a + n, 0)
})
const passClass = computed(() => {
  if (!report.value) return ''
  const r = report.value.executions.pass_rate
  return r >= 0.9 ? '' : r >= 0.7 ? 'warn' : 'danger'
})
const passColor = computed(() => passClass.value === 'danger' ? 'var(--danger)' : passClass.value === 'warn' ? 'var(--warn)' : 'var(--ok)')

// 下一步建议：只根据已有数据推导，不新增任何功能
const nextStep = computed(() => {
  if (!report.value || !overview.value) return null
  const reqs = overview.value.requirements.length
  const cases = overview.value.testcases.length
  const execs = report.value.counts.executions
  if (!reqs) return { title: '导入需求', desc: '没有需求就没有追溯链的起点。可以把需求文档拆成条目导入。', cta: '导入需求', primary: true, action: () => (importDlg.value = true) }
  if (!cases) return { title: '为需求生成用例', desc: '需求已就绪。进需求详情用「智能生成」，一次得到正向/异常/权限/边界用例。', cta: '查看需求', primary: true, action: () => router.push('/requirement/' + overview.value.requirements[0].id) }
  if (!execs) return { title: '执行一次测试计划', desc: '用例有了但还没跑过。建计划批量执行，失败会自动建 BUG。', cta: '去测试计划', primary: true, action: () => go('/plans/') }
  if (openDefects.value) return { title: '处理未关闭缺陷', desc: `当前有 ${openDefects.value} 个未关闭 BUG，先看阻塞主流程的那个。`, cta: '看测试报告', primary: false, action: () => go('/report/') }
  return { title: '跑一次全流程测试', desc: '资产齐了，用一键全流程做整体体检，跑完自动出结论与主管简报。', cta: '全流程测试', primary: true, action: () => go('/pipeline/') }
})
function go(prefix: string) { if (store.currentId) router.push(prefix + store.currentId) }
async function loadCurrent() {
  if (!store.currentId) { overview.value = null; report.value = null; return }
  const id = store.currentId
  async function fetchAll(kind: 'testcases' | 'defects') {
    const rows: any[] = []
    let offset = 0
    const fn = kind === 'testcases' ? api.listTestcases : api.listDefects
    for (let guard = 0; guard < 50; guard++) {
      const page: any = await fn(id, { limit: 200, offset })
      rows.push(...(page[kind] || []))
      if (!page.has_more) break
      offset += 200
    }
    return rows
  }
  overview.value = null; report.value = null
  try {
    const [rq, tcRows, dfRows, rp] = await Promise.all([
      api.listRequirements(id), fetchAll('testcases'), fetchAll('defects'), api.report(id),
    ])
    if (store.currentId !== id) return
    overview.value = { requirements: rq.requirements, testcases: tcRows, defects: dfRows }
    report.value = rp
    assetPage.value = 1
  } catch { /* 项目可能已被删除；禁止将旧项目结果显示给新项目 */ }
}
async function loadCounts() {
  for (const p of store.projects) {
    try { const rp = await api.report(p.id); if(store.projects.some(row=>row.id===p.id))counts.value[p.id] = rp.counts } catch { /* 忽略单个失败 */ }
  }
}
async function createProject() {
  pErr.value = false; pMsg.value = ''
  if (!pName.value.trim() || !pKey.value.trim()) { pErr.value = true; pMsg.value = '项目名和标识都要填'; return }
  try {
    const r = await api.createProject(pName.value.trim(), pKey.value.trim())
    await store.loadProjects(); store.select(r.id)
    projDlg.value = false; pName.value = ''; pKey.value = ''
  } catch (e: any) { pErr.value = true; pMsg.value = e.message }
}
function openCaseDlg() { cMsg.value = ''; caseDlg.value = true }
async function createCase() {
  cErr.value = false; cMsg.value = ''
  if (!store.currentId) { cErr.value = true; cMsg.value = '请先新建或选择一个项目'; return }
  if (!cTitle.value.trim()) { cErr.value = true; cMsg.value = '用例标题不能为空'; return }
  const body: any = { title: cTitle.value.trim(), kind: cKind.value }
  if (cReq.value) body.requirement_id = cReq.value
  try {
    const r = await api.createTestcase(store.currentId, body)
    caseDlg.value = false; cTitle.value = ''
    await loadCurrent(); router.push('/testcase/' + r.id)
  } catch (e: any) { cErr.value = true; cMsg.value = e.message }
}
const fileObj = ref<File | null>(null)
function onFilePick(e: Event) { fileObj.value = (e.target as HTMLInputElement).files?.[0] || null }
async function importFile() {
  iErr.value = false; iMsg.value = ''
  if (!store.currentId) { iErr.value = true; iMsg.value = '请先新建或选择一个项目'; return }
  if (!fileObj.value) return
  try {
    const r = await api.importRequirementsFile(store.currentId, fileObj.value)
    iMsg.value = '文件已解析，导入 ' + r.created.length + ' 条需求'
    fileObj.value = null; await loadCurrent(); tab.value = 'req'
    setTimeout(() => { importDlg.value = false }, 600)
  } catch (e: any) { iErr.value = true; iMsg.value = e.message }
}
async function importDoc() {
  iErr.value = false; iMsg.value = ''
  if (!store.currentId) { iErr.value = true; iMsg.value = '请先新建或选择一个项目'; return }
  if (!doc.value.trim()) { iErr.value = true; iMsg.value = '文档是空的，先把 Markdown 内容粘进来'; return }
  try {
    const r = await api.importRequirements(store.currentId, '需求文档', doc.value)
    iMsg.value = '已拆分导入 ' + r.created.length + ' 条需求'
    doc.value = ''; await loadCurrent(); tab.value = 'req'
    setTimeout(() => { importDlg.value = false }, 600)
  } catch (e: any) { iErr.value = true; iMsg.value = e.message }
}
watch(() => store.currentId, loadCurrent)
watch(() => store.projects.length, loadCounts)
onMounted(async () => { await loadCurrent(); await loadCounts() })
</script>

<style scoped>
/* 说明文字随对话框换行，长项目名也不会溢出确认框。 */
.delete-confirm-check { display:flex; align-items:flex-start; height:auto; max-width:100%; margin:12px 0; white-space:normal; }
.delete-confirm-check :deep(.el-checkbox__label) { white-space:normal; overflow-wrap:anywhere; line-height:1.5; min-width:0; }
.delete-confirm-check :deep(.el-checkbox__input) { margin-top:2px; flex-shrink:0; }
.delete-impact-grid { display:grid; grid-template-columns:1fr 1fr; gap:6px 14px; margin:12px 0; }
.delete-impact-row { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:7px 9px; border:1px solid var(--line); border-radius:8px; }
@media(max-width:600px){.delete-impact-grid{grid-template-columns:1fr}}

/* 项目上下文 & 3D 全息质量指挥舱 */
.projctx {
  position: relative; overflow: hidden;
  display: flex; align-items: center; gap: 14px; margin-bottom: 18px;
  padding: 16px 20px; border-radius: var(--r-lg);
  background:
    radial-gradient(420px 200px at 0% 0%, rgba(52, 211, 153, .12), transparent 68%),
    var(--surface);
  border: 1px solid var(--line-soft);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  box-shadow: var(--shadow-sm);
}
.cockpit-tag {
  display: inline-block;
  margin-left: 8px;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 10px;
  font-weight: 750;
  letter-spacing: .08em;
  color: var(--brand-ink);
  background: var(--brand-soft);
  border: 1px solid rgba(52, 211, 153, .20);
  vertical-align: middle;
}
/* 3D 全链路 5 步闭环态势轨道 */
.orbit-3d {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 18px;
  perspective: 1200px;
}
.orbit-node {
  position: relative;
  padding: 14px 15px;
  border-radius: 14px;
  background: var(--surface);
  border: 1px solid var(--line-soft);
  box-shadow: var(--shadow-sm);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: transform var(--dur) var(--ease-out), border-color var(--dur) var(--ease), box-shadow var(--dur) var(--ease);
}
.orbit-node:hover {
  transform: translateY(-4px);
  border-color: rgba(52, 211, 153, .42);
  box-shadow: var(--shadow-md), var(--glow-brand);
}
.orbit-node.active {
  border-color: rgba(52, 211, 153, .45);
  background: linear-gradient(160deg, var(--brand-soft), var(--surface));
  box-shadow: var(--shadow-sm), inset 0 1px 0 rgba(255, 255, 255, .3);
}
.orbit-node.warn {
  border-color: rgba(251, 113, 133, .45);
}
.on-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.on-step {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  font-weight: 800;
  color: var(--brand);
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--brand-soft);
}
.on-badge {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
}
.on-badge.err {
  color: var(--danger);
}
.on-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--ink);
  margin-top: 2px;
}
.on-sub {
  font-size: 11.5px;
  color: var(--ink-3);
  line-height: 1.4;
}
.on-act {
  margin-top: 6px;
  align-self: flex-start;
  padding: 3px 9px;
  border-radius: 6px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--brand);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all .14s ease;
}
.on-act:hover {
  background: var(--brand-grad);
  color: #04140d;
  border-color: transparent;
  box-shadow: 0 6px 14px -6px rgba(52, 211, 153, .8);
}
.pavatar {
  width: 42px; height: 42px; border-radius: 12px; display: grid; place-items: center;
  background: var(--brand-grad); color: #04140d;
  font-size: 17px; font-weight: 780;
  box-shadow: 0 8px 20px -8px rgba(52, 211, 153, .85), inset 0 1px 0 rgba(255, 255, 255, .45);
}
.pmeta { flex: 1; min-width: 0; }
.pname { font-size: 16px; font-weight: 650; letter-spacing: -.01em; }
.pkey { font-size: 12px; color: var(--ink-3); margin-top: 2px; }
.pactions { display: flex; gap: 8px; flex-wrap: wrap; }
.asset-pager { display: flex; justify-content: flex-end; align-items: center; gap: 10px; padding: 10px 4px 2px; }
.pager-total { font-size: 12px; color: var(--ink-3); }

.cols { display: grid; grid-template-columns: minmax(0, 1fr) 336px; gap: 18px; margin-top: 18px; align-items: start; }
.col-main, .col-side { display: flex; flex-direction: column; gap: 18px; min-width: 0; }

/* 下一步 */
.card-lite {
  display: flex; align-items: center; gap: 14px; padding: 16px 18px; border-radius: var(--r-lg);
  background: var(--brand-grad-soft);
  border: 1px solid rgba(52, 211, 153, .18);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .3);
}
.next-ico {
  width: 38px; height: 38px; border-radius: 11px; flex-shrink: 0; display: grid; place-items: center;
  background: var(--surface); color: var(--brand); box-shadow: var(--shadow-xs);
  transition: transform var(--dur) var(--ease-spring);
}
.card-lite:hover .next-ico { transform: translateX(3px) scale(1.05); }
.next-body { flex: 1; min-width: 0; }
.next-title { font-size: 14px; font-weight: 650; color: var(--ink); letter-spacing: -.01em; }
.next-desc { font-size: 12.5px; color: var(--ink-2); margin-top: 2px; line-height: 1.6; }

/* 快速入口 */
.quick { display: flex; flex-direction: column; gap: 6px; }
.qitem {
  display: flex; align-items: center; gap: 11px; width: 100%; padding: 10px 10px;
  border: none; background: transparent; border-radius: 11px; cursor: pointer;
  font-family: inherit; text-align: left; transition: all .18s var(--ease);
}
.qitem:hover { background: var(--surface-2); transform: translateX(2px); }
.qitem:hover .qgo { opacity: 1; transform: none; }
.qitem:hover .qico { transform: scale(1.08) rotate(-4deg); border-color: rgba(52, 211, 153, .3); }
.qico {
  width: 34px; height: 34px; border-radius: 10px; flex-shrink: 0; display: grid; place-items: center;
  background: var(--surface-2); color: var(--ink-2); border: 1px solid transparent;
  transition: transform var(--dur) var(--ease-spring), border-color var(--dur) var(--ease);
}
.qico.brand { background: var(--brand-grad-soft); color: var(--brand-ink); }
.qtext { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.qtext b { font-size: 13.5px; font-weight: 600; color: var(--ink); }
.qtext i { font-style: normal; font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.qgo { color: var(--ink-4); opacity: 0; transform: translateX(-4px); transition: all .18s var(--ease); }

/* 最近执行 */
.recent { display: flex; align-items: center; gap: 10px; padding: 9px 2px; }
.recent + .recent { box-shadow: inset 0 1px 0 var(--line-soft); }
.rdot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; background: var(--ink-4); }
.rdot.passed { background: var(--ok); }
.rdot.failed { background: var(--danger); }
.rdot.skipped { background: var(--ink-4); }
.rmain { flex: 1; min-width: 0; display: flex; align-items: baseline; gap: 8px; }
.rcode { color: var(--ink-3); flex-shrink: 0; }
.rtitle { color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 13px; }

/* 项目表 */
.projcell { display: flex; align-items: center; gap: 10px; }
.projavatar {
  width: 32px; height: 32px; border-radius: 9px; background: var(--brand-grad-soft); color: var(--brand-ink);
  display: grid; place-items: center; font-weight: 750; flex-shrink: 0;
  border: 1px solid rgba(52, 211, 153, .18);
}
.projname { font-weight: 600; font-size: 13.5px; }
.projkey { font-size: 11.5px; color: var(--ink-3); }

/* 空项目引导 */
.hero {
  display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  gap: 56px; align-items: center;
  padding: 52px 56px; border-radius: 24px;
  background:
    radial-gradient(700px 340px at 0% 0%, rgba(91, 91, 246, .10), transparent 62%),
    radial-gradient(600px 320px at 100% 100%, rgba(18, 198, 165, .10), transparent 60%),
    var(--surface);
  border: 1px solid var(--line-soft);
  box-shadow: var(--shadow-sm);
  overflow: hidden;
}
.hero-copy { max-width: 520px; }
.eyebrow {
  display: inline-flex; align-items: center; gap: 7px;
  font-size: 12px; font-weight: 600; letter-spacing: .02em; color: var(--brand-ink);
  background: var(--brand-soft); padding: 4px 11px 4px 9px; border-radius: 99px;
}
.eyebrow i { width: 6px; height: 6px; border-radius: 50%; background: var(--brand); box-shadow: 0 0 0 3px var(--brand-soft); }
.hero-copy h2 {
  font-size: 40px; font-weight: 700; letter-spacing: -.04em; line-height: 1.1;
  margin: 18px 0 12px;
}
.hero-copy p { font-size: 14.5px; line-height: 1.65; color: var(--ink-2); margin: 0 0 26px; }
.hero-actions { display: flex; gap: 10px; }
.hero-steps { list-style: none; margin: 34px 0 0; padding: 0; display: flex; flex-direction: column; gap: 14px; }
.hero-steps li { display: flex; align-items: flex-start; gap: 12px; }
.hero-steps .n {
  width: 26px; height: 26px; border-radius: 9px; flex-shrink: 0; display: grid; place-items: center;
  font-size: 12px; font-weight: 700; color: var(--brand-ink);
  background: var(--brand-grad-soft);
  border: 1px solid rgba(16, 185, 129, .16);
}
.hero-steps b { display: block; font-size: 14px; font-weight: 600; letter-spacing: -.01em; }
.hero-steps em { font-style: normal; font-size: 12.5px; color: var(--ink-3); line-height: 1.5; }

.hero-art { position: relative; min-width: 0; }
.glow {
  position: absolute; inset: -30px -10px auto auto; width: 320px; height: 320px; border-radius: 50%;
  background: radial-gradient(circle, rgba(16, 185, 129, .22), transparent 65%); filter: blur(8px);
}
.mock {
  position: relative; border-radius: 18px; overflow: hidden; transform: rotate(-1.2deg);
  background: var(--bg-glass); border: 1px solid var(--line);
  backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px);
  box-shadow: var(--shadow-lg), inset 0 1px 0 rgba(255, 255, 255, .08);
}
.mock-bar {
  display: flex; align-items: center; gap: 6px; padding: 11px 14px;
  background: linear-gradient(180deg, var(--surface-2), transparent); border-bottom: 1px solid var(--line-soft);
}
.mock-bar i { width: 9px; height: 9px; border-radius: 50%; background: #dfe2ec; }
.mock-bar i:first-child { background: #ff9c96; }
.mock-bar i:nth-child(2) { background: #ffd08a; }
.mock-bar i:nth-child(3) { background: #9fe3c0; }
.mock-bar span { margin-left: 8px; font-size: 11px; color: var(--ink-3); font-weight: 600; }
.mock-body { padding: 16px; display: flex; flex-direction: column; gap: 12px; }
.mock-kpis { display: grid; grid-template-columns: 1.25fr 1fr; gap: 10px; }
.mk { background: var(--surface-2); border-radius: 12px; padding: 12px 14px; }
.mk.alt { background: var(--brand-grad-soft); }
.mk b { font-size: 26px; font-weight: 700; letter-spacing: -.03em; display: block; }
.mk b span { font-size: 14px; font-weight: 600; color: var(--ink-3); }
.mk small { font-size: 11px; color: var(--ink-3); }
.spark { display: flex; align-items: flex-end; gap: 3px; height: 34px; margin-top: 8px; }
.spark i { flex: 1; border-radius: 3px 3px 0 0; background: var(--brand-grad); opacity: .85; }
.mk-tags { display: flex; gap: 4px; margin-top: 10px; flex-wrap: wrap; }
.mk-tags span { font-size: 10px; font-weight: 600; color: var(--brand-ink); background: var(--brand-soft); padding: 2px 6px; border-radius: 5px; }
.mock-rows { display: flex; flex-direction: column; gap: 2px; }
.mr { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--ink-2); padding: 7px 4px; }
.mr + .mr { border-top: 1px solid var(--line-soft); }
.mr em { margin-left: auto; font-style: normal; font-size: 11px; color: var(--ink-3); }
.dot { width: 7px; height: 7px; border-radius: 50%; }
.dot.ok { background: var(--brand); }
.dot.bad { background: var(--danger); }
.mock-bars { display: flex; align-items: flex-end; gap: 5px; height: 56px; padding-top: 6px; }
.mock-bars i { flex: 1; border-radius: 4px 4px 0 0; background: linear-gradient(180deg, rgba(16,185,129,.65), rgba(16,185,129,.16)); }
.float-card {
  position: absolute; background: var(--bg-glass); border: 1px solid var(--line); border-radius: 12px;
  padding: 9px 13px; font-size: 12px; font-weight: 550; color: var(--ink-2);
  backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
  box-shadow: var(--shadow-md);
  display: flex; align-items: center; gap: 7px;
}
.float-card.c1 { left: -18px; bottom: 40px; animation: floaty 6s ease-in-out infinite alternate; }
.float-card.c2 { right: -10px; top: 34px; animation: floaty 7s ease-in-out infinite alternate-reverse; }
.float-card b { color: var(--ink); font-size: 14px; }
.fc-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--brand); box-shadow: 0 0 0 3px var(--brand-soft); }
@keyframes floaty { from { transform: translateY(0); } to { transform: translateY(-8px); } }

/* 文件上传区 */
.filezone {
  display: flex; align-items: center; gap: 12px; margin-top: 12px; padding: 12px 14px;
  border-radius: 11px; background: var(--surface-2); font-size: 13px; color: var(--ink-2);
}
.filezone .el-icon { font-size: 20px; color: var(--ink-3); }
.filezone .ft { font-weight: 600; font-size: 13px; }
.filezone .fd { font-size: 11.5px; color: var(--ink-3); }
.filezone input[type=file] { max-width: 190px; font-size: 11.5px; }
.filezone .el-button { margin-left: auto; }
</style>
