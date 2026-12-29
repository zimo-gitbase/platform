<template>
  <div class="tm-page">
    <PageHeader title="测试管理">
      <el-button :icon="Refresh" :loading="loading" data-testid="tm-refresh" @click="refreshPage">刷新</el-button>
      <RequirementTools
        v-if="activeTab === 'requirements'"
        :can-write="projectCanWrite"
        :show-browser="!showStart"
        :opening="prdOpening || bbLoading"
        :generating="!!reverse?.running"
        :generation-known="!!reverse?.statusKnown && !reverse?.checking"
        @browse="browserWorkspaceOpen = true"
        @mine="miningModalOpen = true"
        @generate="reverse?.openDialog()"
        @discover="openBlackboxDiscover"
        @preview="openLatestPrd"
        @matrix="router.push(contextAction.to)"
      />
      <template v-else>
        <el-button v-if="projectCanWrite" data-testid="tm-browser-workspace" @click="browserWorkspaceOpen = true">被测产品浏览器</el-button>
        <el-button @click="router.push(contextAction.to)">{{ contextAction.label }}<el-icon class="el-icon--right"><ArrowRight /></el-icon></el-button>
      </template>
      <el-button v-if="projectCanWrite" type="primary" :plain="activeTab === 'requirements'" :icon="Plus" data-testid="tm-create-btn" @click="openCreateDialog">
        {{ createActionLabel }}
      </el-button>
    </PageHeader>

    <el-alert v-if="loadError" class="tm-alert" data-testid="tm-load-error" type="error" :closable="false" show-icon :title="loadError" />
    <el-alert v-if="!dataReady && !loading" class="tm-alert" type="warning" :closable="false" title="项目数据尚未加载，不能判断需求、用例或缺陷数量为零。请修复连接后点击刷新。" />

    <!-- 顶部标签切换：切换 Tab 保持当前左侧选中模块，联动看该模块下的需求/用例/缺陷 -->
    <div class="card tm-tab-shell">
      <el-tabs v-model="activeTab" class="tm-tabs">
        <el-tab-pane :label="`需求管理 (${dataReady ? reqGlobalStatusCounts.active : '—'})`" name="requirements" />
        <el-tab-pane :label="`测试用例 (${dataReady ? testcases.length : '—'})`" name="testcases" />
        <el-tab-pane :label="`缺陷管理 (${dataReady ? defects.length : '—'})`" name="defects" />
      </el-tabs>
    </div>

    <RequirementNextStep v-if="nextStep" :key="projectId" :item="nextStep" :disabled="loading" @go="followStep" />
    <el-alert v-else-if="guideUnavailable" data-testid="tm-guide-unavailable" class="tm-alert"
      type="info" :closable="false" show-icon :title="guideUnavailable" />
    <ReverseRequirements v-if="activeTab === 'requirements'" ref="reverse" :project-id="projectId" :can-write="projectCanWrite" @done="loadAll" />

    <!-- 只有项目需求确实为空时才展示起步指引。模块和筛选结果不决定项目进度。 -->
    <div v-if="dataReady" class="tm-split" :class="{ 'tm-first': showStart && !moduleCatalog.length }">
      <aside v-if="!showStart || moduleCatalog.length" class="card tm-mod-side" data-testid="tm-module-sidebar">
        <div class="mod-head">
          <span class="mod-title">共享业务模块</span>
          <el-button size="small" text v-if="projectCanWrite && catalogByPath.has(selectedModule)" @click="renameSelectedModule">重命名</el-button>
          <el-button size="small" text type="primary" v-if="projectCanWrite" data-testid="tm-add-module-btn" @click="openAddModuleDialog">
            <el-icon><Plus /></el-icon>新建
          </el-button>
        </div>
        <el-input
          v-model="moduleKeyword"
          size="small"
          placeholder="筛选模块…"
          clearable
          class="mod-search"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <div class="mod-list">
          <button
            type="button"
            class="mod-node"
            :class="{ on: selectedModule === ALL_MODULES }"
            data-testid="mod-node-all"
            @click="selectedModule = ALL_MODULES"
          >
            <span class="mod-name">全部模块</span>
            <span class="mod-count">{{ activeList.length }}</span>
          </button>
          <button
            type="button"
            class="mod-node"
            :class="{ on: selectedModule === UNASSIGNED_MODULE }"
            data-testid="mod-node-unassigned"
            @click="selectedModule = UNASSIGNED_MODULE"
          >
            <span class="mod-name">未归类</span>
            <span class="mod-count">{{ unassignedCount }}</span>
          </button>

          <div v-if="visibleModuleNodes.length" class="mod-sep"></div>

          <div
            v-for="node in visibleModuleNodes"
            :key="node.path"
            class="mod-tree-row"
            :style="{ paddingLeft: `${8 + node.depth * 14}px` }"
            :class="{ on: selectedModule === node.path }"
            :data-module-path="node.path"
            @click="selectedModule = node.path"
          >
            <button
              v-if="node.hasChildren"
              type="button"
              class="mod-caret"
              @click.stop="toggleModuleExpand(node.path)"
            >
              <el-icon :class="{ open: isModuleExpanded(node.path) }"><ArrowRight /></el-icon>
            </button>
            <span v-else class="mod-caret-spacer"></span>
            <el-icon class="mod-ico"><Folder /></el-icon>
            <span class="mod-name" :title="node.path">{{ node.label }} <small v-if="node.kind==='technical'">技术</small><small v-if="node.kind==='pending'">待确认</small></span>
            <span class="mod-count">{{ node.count }}</span>
          </div>

          <p v-if="!allModulePaths.length" class="mod-empty">
            暂无自定义模块<template v-if="projectCanWrite">，点上方「新建」添加（支持 <code>父/子</code> 分层）</template>
          </p>
        </div>
      </aside>

      <RequirementGuide
        v-if="showStart"
        :pages="pageModuleCount"
        :has-modules="!!moduleCatalog.length"
        @browse="browserWorkspaceOpen = true"
        @add-module="openAddModuleDialog"
      />
      <section v-else class="tm-mod-main">
        <!-- 当前模块范围的 KPI 概览条 -->
        <div class="tm-kpis" v-if="activeTab === 'requirements'">
          <button type="button" class="kpi-card" :class="{ on: !reqFilter.coverage && !reqFilter.status }" @click="resetReqFilter">
            <span class="kpi-label">当前需求数</span>
            <b class="kpi-val">{{ scopedRequirements.length }}</b>
            <span class="kpi-sub">启用 {{ reqStats.active }} · 归档 {{ reqStats.archived }}</span>
          </button>
          <button type="button" class="kpi-card ok" :class="{ on: reqFilter.coverage === 'covered' }" @click="toggleReqCoverage('covered')">
            <span class="kpi-label">用例关联率</span>
            <b class="kpi-val">{{ reqStats.coverageRate }}%</b>
            <span class="kpi-sub">已关联 {{ reqStats.covered }} 条（含历史）</span>
          </button>
          <button type="button" class="kpi-card danger" :class="{ on: reqFilter.coverage === 'uncovered' }" @click="toggleReqCoverage('uncovered')">
            <span class="kpi-label">未关联用例</span>
            <b class="kpi-val">{{ reqStats.uncovered }}</b>
            <span class="kpi-sub">点击筛选待补用例</span>
          </button>
          <div class="kpi-card warn">
            <span class="kpi-label">关联缺陷</span>
            <b class="kpi-val">{{ reqStats.totalDefects }}</b>
            <span class="kpi-sub">共挂接 {{ reqStats.totalCases }} 条用例</span>
          </div>
        </div>

        <div class="tm-kpis" v-else-if="activeTab === 'testcases'">
          <button type="button" class="kpi-card" :class="{ on: isCaseFilterEmpty }" @click="resetCaseFilter">
            <span class="kpi-label">当前用例数</span>
            <b class="kpi-val">{{ scopedTestcases.length }}</b>
            <span class="kpi-sub">接口 {{ caseStats.api }} · UI {{ caseStats.ui }} · App {{ caseStats.app }}</span>
          </button>
          <button type="button" class="kpi-card warn" :class="{ on: caseFilter.status === 'needs_review' }" @click="toggleCaseStatus('needs_review')">
            <span class="kpi-label">待复核</span>
            <b class="kpi-val">{{ caseStats.needsReview }}</b>
            <span class="kpi-sub">受需求变更影响</span>
          </button>
          <button type="button" class="kpi-card ok" :class="{ on: caseFilter.hasCode === 'yes' }" @click="toggleCaseHasCode('yes')">
            <span class="kpi-label">脚本自动化率</span>
            <b class="kpi-val">{{ caseStats.codeRate }}%</b>
            <span class="kpi-sub">已生成 {{ caseStats.withCode }} / {{ scopedTestcases.length }}</span>
          </button>
          <button type="button" class="kpi-card danger" :class="{ on: caseFilter.lastStatus === 'failed' }" @click="toggleCaseLastStatus('failed')">
            <span class="kpi-label">最近执行失败</span>
            <b class="kpi-val">{{ caseStats.lastFailed }}</b>
            <span class="kpi-sub">通过 {{ caseStats.lastPassed }} · 未执行 {{ caseStats.neverRun }}</span>
          </button>
        </div>

        <div class="tm-kpis" v-else>
          <button type="button" class="kpi-card" :class="{ on: isDefectFilterEmpty }" @click="resetDefectFilter">
            <span class="kpi-label">当前缺陷数</span>
            <b class="kpi-val">{{ scopedDefects.length }}</b>
            <span class="kpi-sub">未关闭 {{ defectStats.open }} 条</span>
          </button>
          <button type="button" class="kpi-card danger" :class="{ on: defectFilter.severity === 'high' }" @click="toggleDefectSeverity('high')">
            <span class="kpi-label">阻断 / 严重</span>
            <b class="kpi-val">{{ defectStats.high }}</b>
            <span class="kpi-sub">优先分诊处理</span>
          </button>
          <button type="button" class="kpi-card warn" :class="{ on: defectFilter.status === 'fixed' }" @click="toggleDefectStatus('fixed')">
            <span class="kpi-label">已修复待验证</span>
            <b class="kpi-val">{{ defectStats.fixed }}</b>
            <span class="kpi-sub">处理中 {{ defectStats.active }} · 重开 {{ defectStats.reopened }}</span>
          </button>
          <button type="button" class="kpi-card ok" :class="{ on: defectFilter.synced === 'yes' }" @click="toggleDefectSynced('yes')">
            <span class="kpi-label">外部同步 / AI 分诊</span>
            <b class="kpi-val">{{ defectStats.synced }} / {{ defectStats.triaged }}</b>
            <span class="kpi-sub">点击筛出已同步缺陷</span>
          </button>
        </div>

        <div class="card tm-card">
          <div class="tm-scope-bar">
            <span class="scope-badge" data-testid="tm-current-module-badge">
              <el-icon><Folder /></el-icon>{{ selectedModuleLabel }}
            </span>
            <el-button
              v-if="selectedModule !== ALL_MODULES"
              size="small"
              link
              @click="selectedModule = ALL_MODULES"
            >查看全部</el-button>
            <span class="tm-spacer"></span>
            <el-radio-group v-if="activeTab === 'defects'" v-model="defectViewMode" size="small" data-testid="defect-view-switch">
              <el-radio-button value="table">列表</el-radio-button>
              <el-radio-button value="board">看板</el-radio-button>
            </el-radio-group>
            <el-input
              v-model="currentKeyword"
              :placeholder="searchPlaceholder"
              clearable
              size="small"
              style="width: 230px;"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>
          </div>

          <!-- 独立筛选工具栏 -->
          <div v-if="activeTab === 'requirements'" class="tm-filters">
            <el-radio-group
              :model-value="reqFilter.status"
              size="small"
              data-testid="req-status-switch"
              @update:model-value="(val: any) => onReqStatusChange(String(val || ''))"
            >
              <el-radio-button value="active">启用 ({{ reqGlobalStatusCounts.active }})</el-radio-button>
              <el-radio-button value="archived">归档 ({{ reqGlobalStatusCounts.archived }})</el-radio-button>
              <el-radio-button value="">全部 ({{ requirements.length }})</el-radio-button>
            </el-radio-group>
            <el-select v-model="reqFilter.coverage" placeholder="用例关联" clearable size="small" style="width: 116px;">
              <el-option label="已关联" value="covered" />
              <el-option label="未关联" value="uncovered" />
            </el-select>
            <el-select v-if="reqIterations.length" v-model="reqFilter.iteration" placeholder="迭代" clearable size="small" style="width: 126px;">
              <el-option v-for="it in reqIterations" :key="it" :label="it" :value="it" />
            </el-select>
            <el-button v-if="reqFilter.coverage || reqFilter.iteration || reqFilter.keyword || (reqGlobalStatusCounts.archived && reqFilter.status !== 'active')" size="small" link @click="resetReqFilter">重置筛选</el-button>
            <span class="tm-spacer"></span>
            <span class="tm-count">显示 <b>{{ currentFilteredTotal }}</b> / {{ scopedRequirements.length }} 条</span>
          </div>

          <div v-else-if="activeTab === 'testcases'" class="tm-filters">
            <el-select v-model="caseFilter.kind" placeholder="类型" clearable size="small" style="width: 94px;">
              <el-option label="接口" value="api" />
              <el-option label="UI" value="ui" />
              <el-option label="App" value="app" />
              <el-option label="其他" value="other" />
            </el-select>
            <el-select v-model="caseFilter.priority" placeholder="优先级" clearable size="small" style="width: 96px;">
              <el-option v-for="p in ['P0', 'P1', 'P2', 'P3']" :key="p" :label="p" :value="p" />
            </el-select>
            <el-select v-model="caseFilter.status" placeholder="状态" clearable size="small" style="width: 118px;">
              <el-option label="草稿" value="draft" />
              <el-option label="启用" value="active" />
              <el-option label="待复核" value="needs_review" />
              <el-option label="停用" value="disabled" />
            </el-select>
            <el-select v-model="caseFilter.origin" placeholder="来源" clearable size="small" style="width: 102px;">
              <el-option v-for="o in caseOrigins" :key="o" :label="originLabel(o)" :value="o" />
            </el-select>
            <el-select v-model="caseFilter.hasCode" placeholder="脚本" clearable size="small" style="width: 106px;">
              <el-option label="已生成脚本" value="yes" />
              <el-option label="未生成脚本" value="no" />
            </el-select>
            <el-select v-model="caseFilter.lastStatus" placeholder="最近执行" clearable size="small" style="width: 108px;">
              <el-option label="通过" value="passed" />
              <el-option label="失败" value="failed" />
              <el-option label="异常" value="error" />
              <el-option label="跳过" value="skipped" />
              <el-option label="未执行" value="none" />
            </el-select>
            <el-button v-if="!isCaseFilterEmpty" size="small" link @click="resetCaseFilter">重置筛选</el-button>
            <span class="tm-spacer"></span>
            <span class="tm-count">显示 <b>{{ currentFilteredTotal }}</b> / {{ scopedTestcases.length }} 条</span>
          </div>

          <div v-else class="tm-filters">
            <el-select v-model="defectFilter.severity" placeholder="严重度" clearable size="small" style="width: 112px;">
              <el-option label="阻断 / 严重" value="high" />
              <el-option label="阻断" value="blocker" />
              <el-option label="严重" value="critical" />
              <el-option label="一般" value="major" />
              <el-option label="轻微" value="minor" />
            </el-select>
            <el-select v-model="defectFilter.status" placeholder="状态" clearable size="small" style="width: 108px;">
              <el-option v-for="st in DEFECT_STATUS_OPTIONS" :key="st.value" :label="st.label" :value="st.value" />
            </el-select>
            <el-select v-model="defectFilter.source" placeholder="来源" clearable size="small" style="width: 108px;">
              <el-option v-for="src in defectSources" :key="src" :label="sourceLabel(src)" :value="src" />
            </el-select>
            <el-select v-model="defectFilter.synced" placeholder="外部同步" clearable size="small" style="width: 104px;">
              <el-option label="已同步" value="yes" />
              <el-option label="未同步" value="no" />
            </el-select>
            <el-select v-model="defectFilter.triaged" placeholder="AI 分诊" clearable size="small" style="width: 104px;">
              <el-option label="已分诊" value="yes" />
              <el-option label="未分诊" value="no" />
            </el-select>
            <el-button v-if="!isDefectFilterEmpty" size="small" link @click="resetDefectFilter">重置筛选</el-button>
            <span class="tm-spacer"></span>
            <span class="tm-count">显示 <b>{{ currentFilteredTotal }}</b> / {{ scopedDefects.length }} 条</span>
          </div>

          <!-- 1. 需求管理列表 -->
          <el-table v-if="activeTab === 'requirements'" :data="paged" v-loading="loading" stripe>
            <template #empty><TableEmpty :sub="emptySub" /></template>
            <el-table-column prop="code" label="编号" width="106">
              <template #default="{ row }">
                <el-link type="primary" @click="router.push(`/requirement/${row.id}`)">{{ row.code }}</el-link>
              </template>
            </el-table-column>
            <el-table-column prop="title" label="需求标题" min-width="200" show-overflow-tooltip />
            <el-table-column label="功能模块" width="150">
              <template #default="{ row }">
                <el-select
                  :model-value="row.module || ''"
                  size="small"
                  filterable
                  allow-create
                  default-first-option
                  clearable
                  placeholder="未归类"
                  :disabled="moduleBusyKey === `requirement:${row.id}`"
                  @change="(val: string) => changeRowModule('requirement', row, val)"
                >
                  <el-option v-for="m in allModulePaths" :key="m" :label="m" :value="m" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="版本" width="64">
              <template #default="{ row }">v{{ row.current_version || 1 }}</template>
            </el-table-column>
            <el-table-column label="用例关联" width="122">
              <template #default="{ row }">
                <el-tag v-if="!row.case_count" size="small" type="danger" effect="plain">未关联</el-tag>
                <el-tag v-else-if="row.current_active_case_ids?.length === 0" size="small" type="warning" title="仅关联旧版本或未启用的用例">待检查 · {{ row.case_count }}</el-tag>
                <el-tag v-else size="small" type="success" effect="light">已关联 · {{ row.case_count }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="缺陷" width="62" align="center">
              <template #default="{ row }">
                <span :class="{ 'tm-num-danger': row.defect_count > 0 }">{{ row.defect_count || 0 }}</span>
              </template>
            </el-table-column>
            <el-table-column label="负责人" width="90">
              <template #default="{ row }">{{ row.owner || '—' }}</template>
            </el-table-column>
            <el-table-column label="状态" width="76">
              <template #default="{ row }">
                <el-button v-if="row.needs_review && row.status === 'active'" size="small" type="warning" link @click="router.push(`/requirement/${row.id}#review`)">待核对</el-button>
                <el-tag v-else size="small" :type="row.status === 'active' ? 'success' : 'info'">{{ reqStatus(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="112" align="right" fixed="right">
              <template #default="{ row }">
                <el-button size="small" link @click="previewEntity('requirement', row)">预览</el-button>
                <el-button size="small" link type="primary" @click="router.push(`/requirement/${row.id}`)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>

          <!-- 2. 测试用例列表 -->
          <el-table v-else-if="activeTab === 'testcases'" :data="paged" v-loading="loading" stripe>
            <template #empty><TableEmpty :sub="emptySub" /></template>
            <el-table-column prop="code" label="编号" width="102">
              <template #default="{ row }">
                <el-link type="primary" @click="router.push(`/testcase/${row.id}`)">{{ row.code }}</el-link>
              </template>
            </el-table-column>
            <el-table-column prop="title" label="用例标题" min-width="200" show-overflow-tooltip />
            <el-table-column label="功能模块" width="146">
              <template #default="{ row }">
                <el-select
                  :model-value="row.module || ''"
                  size="small"
                  filterable
                  allow-create
                  default-first-option
                  clearable
                  placeholder="未归类"
                  :disabled="moduleBusyKey === `testcase:${row.id}`"
                  @change="(val: string) => changeRowModule('testcase', row, val)"
                >
                  <el-option v-for="m in allModulePaths" :key="m" :label="m" :value="m" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="类型" width="70">
              <template #default="{ row }">
                <el-tag size="small" effect="plain">{{ kindLabel(row.kind) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="优先级" width="68">
              <template #default="{ row }">
                <el-tag size="small" :type="priorityType(row.priority)" effect="light">{{ row.priority || 'P2' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="关联需求" width="110" show-overflow-tooltip>
              <template #default="{ row }">
                <span v-if="row.requirement_codes?.length" class="tm-codes">{{ row.requirement_codes.join(', ') }}</span>
                <span v-else class="dim">未关联</span>
              </template>
            </el-table-column>
            <el-table-column label="脚本" width="78">
              <template #default="{ row }">
                <el-tag size="small" :type="row.has_code ? 'success' : 'info'" effect="plain">{{ row.has_code ? '已生成' : '未生成' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="最近结果" width="84">
              <template #default="{ row }">
                <el-tag v-if="row.last_status" size="small" :type="execResultType(row.last_status)">{{ execResultLabel(row.last_status) }}</el-tag>
                <span v-else class="dim">未执行</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="82">
              <template #default="{ row }">
                <el-tag size="small" :type="caseStatusType(row.status)">{{ caseStatus(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="112" align="right" fixed="right">
              <template #default="{ row }">
                <el-button size="small" link @click="previewEntity('testcase', row)">预览</el-button>
                <el-button size="small" link type="primary" @click="router.push(`/testcase/${row.id}`)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>

          <!-- 3A. 缺陷管理：列表视图 -->
          <el-table v-else-if="defectViewMode === 'table'" :data="paged" v-loading="loading" stripe>
            <template #empty><TableEmpty :sub="emptySub" /></template>
            <el-table-column prop="code" label="编号" width="102">
              <template #default="{ row }">
                <el-link type="danger" @click="router.push(`/defect/${row.id}`)">{{ row.code }}</el-link>
              </template>
            </el-table-column>
            <el-table-column prop="title" label="缺陷标题" min-width="200" show-overflow-tooltip />
            <el-table-column label="功能模块" width="146">
              <template #default="{ row }">
                <el-select
                  :model-value="row.module || ''"
                  size="small"
                  filterable
                  allow-create
                  default-first-option
                  clearable
                  placeholder="未归类"
                  :disabled="moduleBusyKey === `defect:${row.id}`"
                  @change="(val: string) => changeRowModule('defect', row, val)"
                >
                  <el-option v-for="m in allModulePaths" :key="m" :label="m" :value="m" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="严重度" width="78">
              <template #default="{ row }">
                <el-tag size="small" :type="severityType(row.severity)">{{ severityLabel(row.severity) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="118">
              <template #default="{ row }">
                <el-select
                  :model-value="row.status"
                  size="small"
                  class="tm-status-select"
                  :disabled="statusBusyId === row.id"
                  @change="(val: string) => quickChangeDefectStatus(row, val)"
                >
                  <el-option v-for="st in DEFECT_STATUS_OPTIONS" :key="st.value" :label="st.label" :value="st.value" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="来源" width="84">
              <template #default="{ row }">{{ sourceLabel(row.source) }}</template>
            </el-table-column>
            <el-table-column label="指派人" width="88">
              <template #default="{ row }">{{ row.assignee || '未指派' }}</template>
            </el-table-column>
            <el-table-column label="智能/同步" width="96">
              <template #default="{ row }">
                <el-tag v-if="row.has_ai_triage" size="small" type="success" effect="plain" class="tm-mini-tag">AI</el-tag>
                <el-tag v-if="row.external_id" size="small" type="info" effect="plain" class="tm-mini-tag">{{ row.external_id }}</el-tag>
                <span v-if="!row.has_ai_triage && !row.external_id" class="dim">—</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="112" align="right" fixed="right">
              <template #default="{ row }">
                <el-button size="small" link @click="previewEntity('defect', row)">预览</el-button>
                <el-button size="small" link type="primary" @click="router.push(`/defect/${row.id}`)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>

          <!-- 3B. 缺陷管理：状态看板视图 -->
          <div v-else class="tm-board" v-loading="loading" data-testid="defect-kanban-board">
            <div v-for="col in boardColumns" :key="col.value" class="board-col">
              <div class="board-head">
                <span class="board-title">{{ col.label }}</span>
                <span class="board-count">{{ col.items.length }}</span>
              </div>
              <div class="board-body">
                <div v-for="d in col.items" :key="d.id" class="board-card">
                  <div class="bc-top">
                    <el-link type="danger" @click="router.push(`/defect/${d.id}`)">{{ d.code }}</el-link>
                    <el-tag size="small" :type="severityType(d.severity)">{{ severityLabel(d.severity) }}</el-tag>
                  </div>
                  <div class="bc-title" @click="previewEntity('defect', d)">{{ d.title }}</div>
                  <div class="bc-meta">
                    <span>{{ d.module || '未归类' }}</span>
                    <span>{{ d.assignee || '未指派' }}</span>
                  </div>
                  <div class="bc-actions">
                    <el-select
                      :model-value="d.status"
                      size="small"
                      style="width: 100%;"
                      :disabled="statusBusyId === d.id"
                      @change="(val: string) => quickChangeDefectStatus(d, val)"
                    >
                      <el-option v-for="st in DEFECT_STATUS_OPTIONS" :key="st.value" :label="st.label" :value="st.value" />
                    </el-select>
                  </div>
                </div>
                <div v-if="!col.items.length" class="board-empty">暂无</div>
              </div>
            </div>
          </div>

          <div v-if="(activeTab !== 'defects' || defectViewMode === 'table') && currentFilteredTotal > pageSize" class="tm-foot">
            <span class="dim">第 {{ pageStart }}–{{ pageEnd }} 条，共 {{ currentFilteredTotal }} 条</span>
            <el-pagination
              v-model:current-page="currentPage"
              :page-size="pageSize"
              :pager-count="5"
              layout="prev, pager, next"
              :total="currentFilteredTotal"
              background
            />
          </div>
        </div>
      </section>
    </div>

    <!-- 双源深度需求挖掘 & PRD 逆向工作台 -->
    <BrowserWorkspace v-model="browserWorkspaceOpen" :project-id="projectId" @modules-changed="loadAll" />
    <RequirementMiningModal
      v-model="miningModalOpen"
      :project-id="projectId"
      @applied="loadAll"
      @preview-prd="handlePreviewPrd"
    />

    <!-- 平台内 PRD 可视化预览抽屉（Markdown 排版 + 目录树 + Mermaid 渲染） -->
    <PrdPreviewDrawer
      v-model="prdDrawerOpen"
      :run-id="prdPreviewState.runId"
      :document-id="prdPreviewState.documentId"
      :title="prdPreviewState.title"
      :subtitle="prdPreviewState.subtitle"
    />

    <!-- 黑盒发掘需求预览与确认弹窗 -->
    <el-dialog v-model="bbDialogOpen" title="黑盒逆向发掘需求" width="min(680px, calc(100% - 40px))" append-to-body align-center class="tm-form-dialog" data-testid="tm-blackbox-dialog">
      <p class="bb-tip">
        基于当前项目已采集的 <b>{{ bbPreview.total_pages }}</b> 个页面与 <b>{{ bbPreview.total_apis }}</b> 个接口，
        按功能模块聚合生成需求与黑盒证据链（<code>blackbox:page/api</code>，置信度 <code>medium</code>）。重复项自动跳过。
      </p>
      <el-alert v-if="bbError" type="warning" :closable="false" show-icon :title="bbError" style="margin-bottom: 12px;" />
      <el-table v-else :data="bbPreview.preview" size="small" max-height="320" stripe>
        <el-table-column prop="module" label="模块" width="120" show-overflow-tooltip />
        <el-table-column prop="title" label="将生成的需求标题" min-width="220" show-overflow-tooltip />
        <el-table-column label="资产" width="110" align="center">
          <template #default="{ row }">{{ row.page_count }}页 / {{ row.api_count }}接口</template>
        </el-table-column>
        <el-table-column prop="evidence_count" label="证据" width="58" align="center" />
        <el-table-column label="操作" width="84" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.exists ? 'info' : 'success'" effect="plain">
              {{ row.exists ? '已存在' : '新增' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
      <div class="bb-opts" v-if="!bbError">
        <el-checkbox v-model="bbUseLlm">启用 AI 深化表述（未配置大模型时自动回退规则版）</el-checkbox>
      </div>
      <template #footer>
        <el-button @click="bbDialogOpen = false">取消</el-button>
        <el-button
          v-if="!bbError"
          type="primary"
          :loading="bbLoading"
          :disabled="!bbNewCount"
          data-testid="tm-blackbox-confirm"
          @click="confirmBlackboxDiscover"
        >确认生成入库（{{ bbNewCount }} 条新增）</el-button>
      </template>
    </el-dialog>

    <!-- 新建功能模块弹窗 -->
    <el-dialog v-model="modDialogOpen" title="新建功能模块" width="min(420px, calc(100% - 40px))" append-to-body align-center class="tm-form-dialog">
      <el-form label-position="top" @submit.prevent>
        <el-form-item label="模块名称（支持用 / 表示层级，如：账号认证/登录）" required>
          <el-input v-model="newModuleInput" placeholder="例如：账号认证/登录" @keyup.enter="confirmAddModule" />
          <el-radio-group v-model="newModuleKind"><el-radio value="manual">人工业务模块</el-radio><el-radio value="technical">技术模块</el-radio><el-radio value="pending">待确认</el-radio></el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="modDialogOpen = false">取消</el-button>
        <el-button type="primary" data-testid="tm-confirm-add-module" @click="confirmAddModule">确定</el-button>
      </template>
    </el-dialog>

    <!-- 新建需求弹窗 -->
    <el-dialog v-model="reqDialogOpen" title="新建需求" width="min(520px, calc(100% - 40px))" append-to-body align-center class="tm-form-dialog">
      <el-form label-position="top">
        <el-form-item label="需求标题" required>
          <el-input v-model="reqForm.title" placeholder="例如：用户支持手机号验证码登录" />
        </el-form-item>
        <el-form-item label="所属功能模块">
          <el-select v-model="reqForm.module" filterable allow-create default-first-option clearable placeholder="选择或输入模块（如：账号认证/登录）" style="width: 100%;">
            <el-option v-for="m in allModulePaths" :key="m" :label="m" :value="m" />
          </el-select>
        </el-form-item>
        <el-form-item label="需求内容">
          <el-input v-model="reqForm.content" type="textarea" :rows="4" placeholder="描述业务目标、输入输出与边界条件" />
        </el-form-item>
        <el-form-item label="验收标准">
          <el-input v-model="reqForm.acceptance_criteria" type="textarea" :rows="3" placeholder="可逐条列出验收条件" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reqDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="createBusy" @click="submitCreateRequirement">创建</el-button>
      </template>
    </el-dialog>

    <!-- 新建用例弹窗 -->
    <el-dialog v-model="caseDialogOpen" title="新建测试用例" width="min(520px, calc(100% - 40px))" append-to-body align-center class="tm-form-dialog">
      <el-form label-position="top">
        <el-form-item label="用例标题" required>
          <el-input v-model="caseForm.title" placeholder="例如：正确账号密码登录成功并跳转工作台" />
        </el-form-item>
        <el-form-item label="所属功能模块">
          <el-select v-model="caseForm.module" filterable allow-create default-first-option clearable placeholder="不填则自动继承关联需求的模块" style="width: 100%;">
            <el-option v-for="m in allModulePaths" :key="m" :label="m" :value="m" />
          </el-select>
        </el-form-item>
        <el-form-item label="用例类型">
          <el-select v-model="caseForm.kind" style="width: 100%;">
            <el-option label="接口 (API)" value="api" />
            <el-option label="UI 自动化" value="ui" />
            <el-option label="App 自动化" value="app" />
            <el-option label="其他" value="other" />
          </el-select>
        </el-form-item>
        <el-form-item :label="activeTab === 'requirements' ? '关联需求' : '关联需求（可选）'">
          <el-select v-model="caseForm.requirement_id" :disabled="activeTab === 'requirements'" clearable filterable placeholder="选择要挂接的需求" style="width: 100%;">
            <el-option v-for="r in requirements" :key="r.id" :label="`${r.code} · ${r.title}`" :value="r.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="前置条件">
          <el-input v-model="caseForm.preconditions" placeholder="例如：测试环境已启动且存在测试账号" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="caseDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="createBusy" @click="submitCreateCase">创建</el-button>
      </template>
    </el-dialog>

    <!-- 手工提 BUG 弹窗 -->
    <el-dialog v-model="defectDialogOpen" title="手工提交缺陷" width="min(520px, calc(100% - 40px))" append-to-body align-center class="tm-form-dialog">
      <el-form label-position="top">
        <el-form-item label="缺陷标题" required>
          <el-input v-model="defectForm.title" placeholder="例如：登录页窄屏下提交按钮被遮挡" />
        </el-form-item>
        <el-form-item label="所属功能模块">
          <el-select v-model="defectForm.module" filterable allow-create default-first-option clearable placeholder="选择或输入模块（如：账号认证/登录）" style="width: 100%;">
            <el-option v-for="m in allModulePaths" :key="m" :label="m" :value="m" />
          </el-select>
        </el-form-item>
        <el-form-item label="严重度">
          <el-select v-model="defectForm.severity" style="width: 100%;">
            <el-option label="阻断 (Blocker)" value="blocker" />
            <el-option label="严重 (Critical)" value="critical" />
            <el-option label="一般 (Major)" value="major" />
            <el-option label="轻微 (Minor)" value="minor" />
          </el-select>
        </el-form-item>
        <el-form-item label="问题描述">
          <el-input v-model="defectForm.description" type="textarea" :rows="3" placeholder="实际结果与预期结果差异" />
        </el-form-item>
        <el-form-item label="复现步骤（每行一步）">
          <el-input v-model="defectForm.reproduce_steps" type="textarea" :rows="3" placeholder="1. 打开登录页&#10;2. 调整窗口宽度..." />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="defectDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="createBusy" @click="submitCreateDefect">提交缺陷</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script lang="ts">
const ALL_MODULES = '__all__'
const UNASSIGNED_MODULE = '__unassigned__'

type TabStateCache = {
  selectedModule: string
  expandedModules: string[]
  reqFilter: { keyword: string; status: string; coverage: string; iteration: string }
  reqStatusTouched: boolean
  caseFilter: { keyword: string; kind: string; priority: string; status: string; origin: string; hasCode: string; lastStatus: string }
  defectFilter: { keyword: string; severity: string; status: string; source: string; synced: string; triaged: string }
  defectViewMode: 'table' | 'board'
  pages: { requirements: number; testcases: number; defects: number }
}
const tabStateByProject = new Map<number, TabStateCache>()
function getOrCreateTabState(pid: number): TabStateCache {
  let st = tabStateByProject.get(pid)
  if (!st) {
    st = {
      selectedModule: ALL_MODULES,
      expandedModules: [],
      reqFilter: { keyword: '', status: '', coverage: '', iteration: '' },
      reqStatusTouched: false,
      caseFilter: { keyword: '', kind: '', priority: '', status: '', origin: '', hasCode: '', lastStatus: '' },
      defectFilter: { keyword: '', severity: '', status: '', source: '', synced: '', triaged: '' },
      defectViewMode: 'table',
      pages: { requirements: 1, testcases: 1, defects: 1 },
    }
    tabStateByProject.set(pid, st)
  }
  return st
}
function normalizeModulePath(raw: string): string {
  return String(raw || '')
    .replace(/\\/g, '/')
    .split('/')
    .map((s) => s.trim())
    .filter(Boolean)
    .join('/')
    .slice(0, 120)
}
</script>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '../components/PageHeader.vue'
import TableEmpty from '../components/TableEmpty.vue'
import ReverseRequirements from '../components/ReverseRequirements.vue'
import RequirementGuide from '../components/RequirementGuide.vue'
import RequirementNextStep from '../components/RequirementNextStep.vue'
import { nextRequirementStep, type Recommendation } from '../requirementProgress'
import RequirementTools from '../components/RequirementTools.vue'
import { Search, Refresh, ArrowRight, Plus, Folder } from '@element-plus/icons-vue'
import RequirementMiningModal from '../components/RequirementMiningModal.vue'
import BrowserWorkspace from '../components/BrowserWorkspace.vue'
import PrdPreviewDrawer from '../components/PrdPreviewDrawer.vue'
import { api } from '../api'
import { usePlatformStore } from '../store'
import { openEntityDrawer, type EntityKind } from '../navigation'

const route = useRoute()
const router = useRouter()
const store = usePlatformStore()

const projectId = computed(() => Number(route.params.projectId) || store.currentId || 0)
// The route's project, not a stale or absent global selection, controls the
// new entry points. An unverified project never defaults to owner.
const projectCanWrite = computed(() => {
  if (!store.projectsLoaded) return false
  const p = store.projects.find(row => row.id === projectId.value)
  return !!p && (typeof p.can_write === 'boolean' ? p.can_write : ['owner', 'admin', 'tester'].includes(p.role))
})
const emptySub = computed(() => {
  if (activeTab.value === 'requirements' && requirements.value.length) {
    return selectedModule.value === ALL_MODULES
      ? '没有符合当前筛选条件的需求，请调整搜索词或筛选条件。'
      : '当前模块下没有匹配的需求，可查看全部模块或调整筛选条件。'
  }
  if (!projectCanWrite.value) return '当前项目为只读，可切换模块或调整筛选条件。'
  if (activeTab.value === 'testcases' && !testcases.value.length) return '可从需求管理关联用例，也可直接新建用例。'
  if (activeTab.value === 'defects' && !defects.value.length) return '发现问题后可手工提交缺陷，在这里跟踪处理进度。'
  return '可切换模块、调整筛选条件或点击右上角新建。'
})
const loading = ref(false)
const loadError = ref('')
const dataReady = ref(false)
const statusBusyId = ref<number | null>(null)
const moduleBusyKey = ref('')
const createBusy = ref(false)

const requirements = ref<any[]>([])
const testcases = ref<any[]>([])
const defects = ref<any[]>([])

type TabKey = 'requirements' | 'testcases' | 'defects'
const TABS: TabKey[] = ['requirements', 'testcases', 'defects']
const DEFECT_STATUS_OPTIONS = [
  { value: 'new', label: '新建' },
  { value: 'assigned', label: '已指派' },
  { value: 'fixing', label: '修复中' },
  { value: 'fixed', label: '已修复' },
  { value: 'verified', label: '已验证' },
  { value: 'closed', label: '已关闭' },
  { value: 'reopened', label: '重新打开' },
]

// 模块目录与筛选状态均按项目独立缓存，切换 Tab 不丢失
const cachedState = getOrCreateTabState(projectId.value)
const selectedModule = ref<string>(cachedState.selectedModule)
const expandedSet = ref<Set<string>>(new Set(cachedState.expandedModules))
const moduleKeyword = ref('')
const reqFilter = reactive(cachedState.reqFilter)
const caseFilter = reactive(cachedState.caseFilter)
const defectFilter = reactive(cachedState.defectFilter)
const defectViewMode = ref<'table' | 'board'>(cachedState.defectViewMode)
const pages = reactive<Record<TabKey, number>>(cachedState.pages)
const pageSize = 20

watch(selectedModule, (v) => {
  cachedState.selectedModule = v
  pages.requirements = 1
  pages.testcases = 1
  pages.defects = 1
})
watch(defectViewMode, (v) => { cachedState.defectViewMode = v })

// Central server-backed catalog. Existing text-only assets remain visible as legacy
// labels, but do not create or mutate the catalog implicitly.
const moduleCatalog = ref<any[]>([])
const catalogByPath = computed(() => new Map(moduleCatalog.value.map(m=>[m.path,m])))
const catalogById = computed(() => new Map(moduleCatalog.value.map(m=>[m.id,m])))
function effectiveModule(row:any):string { return catalogById.value.get(row.module_id)?.path || '' }
async function saveCustomModule(mod: string, kind = 'manual') {
  const clean = normalizeModulePath(mod)
  if (!clean) return ''
  if (!catalogByPath.value.has(clean)) {
    await api.changeProductModules(projectId.value,{action:'create_path',path:clean,kind})
    const r=await api.productModules(projectId.value)
    moduleCatalog.value=r.modules||[]
  }
  return clean
}

const activeTab = computed<TabKey>({
  get() {
    const raw = String(route.params.tab || '')
    return (TABS as string[]).includes(raw) ? (raw as TabKey) : 'requirements'
  },
  set(tab) {
    if (route.params.tab === tab) return
    router.push(`/test-mgmt/${projectId.value}/${tab}`)
  },
})

const reqGlobalStatusCounts = computed(() => {
  const active = requirements.value.filter((r) => r.status === 'active').length
  return { active, archived: requirements.value.length - active }
})

// 需求 Tab 下左侧模块树计数跟随「启用 / 归档 / 全部」视图同步，确保模块分布与 PRD 1:1 对应
const sidebarRequirements = computed(() => {
  if (!reqFilter.status) return requirements.value
  return requirements.value.filter((r) => r.status === reqFilter.status)
})

const activeList = computed<any[]>(() => {
  if (activeTab.value === 'testcases') return testcases.value
  if (activeTab.value === 'defects') return defects.value
  return sidebarRequirements.value
})

function onReqStatusChange(next: string) {
  cachedState.reqStatusTouched = true
  reqFilter.status = next
  selectedModule.value = ALL_MODULES
}

// 汇总项目下全部模块路径（当前视图资产 + 自定义模块，自动补齐中间父节点）
const allModulePaths = computed<string[]>(() => {
  const set = new Set<string>()
  const collect = (raw: string) => {
    const clean = normalizeModulePath(raw)
    if (!clean) return
    const parts = clean.split('/')
    for (let i = 1; i <= parts.length; i++) {
      set.add(parts.slice(0, i).join('/'))
    }
  }
  moduleCatalog.value.forEach(m=>collect(m.path))
  return Array.from(set).sort((a, b) => a.localeCompare(b, 'zh-CN'))
})

function matchesModule(row: any, target: string): boolean {
  const clean = effectiveModule(row)
  if (target === ALL_MODULES) return true
  if (target === UNASSIGNED_MODULE) return !clean
  return clean === target || clean.startsWith(`${target}/`)
}

const unassignedCount = computed(() => activeList.value.filter((r) => !effectiveModule(r)).length)

interface ModuleTreeNode {
  path: string
  label: string
  depth: number
  hasChildren: boolean
  count: number
  kind?: string
}

const moduleTreeNodes = computed<ModuleTreeNode[]>(() => {
  const paths = allModulePaths.value
  const pathSet = new Set(paths)
  const nodes: ModuleTreeNode[] = []
  for (const p of paths) {
    const parts = p.split('/')
    const parent = parts.length > 1 ? parts.slice(0, -1).join('/') : ''
    const hasChildren = paths.some((other) => other.startsWith(`${p}/`))
    const count = activeList.value.filter((item) => matchesModule(item, p)).length
    // 确保新模块默认展开父节点便于直观查看
    if (parent && pathSet.has(parent) && !cachedState.expandedModules.includes(parent) && !expandedSet.value.has(parent)) {
      // 保持默认展开：只在用户手动点击折叠后才收起
    }
    nodes.push({ path: p, label: parts[parts.length - 1], depth: parts.length - 1, hasChildren, count, kind: catalogByPath.value.get(p)?.kind })
  }
  return nodes
})

const collapsedModules = ref<Set<string>>(new Set())
function isModuleExpanded(path: string): boolean {
  return !collapsedModules.value.has(path)
}
function toggleModuleExpand(path: string) {
  const next = new Set(collapsedModules.value)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  collapsedModules.value = next
}

const visibleModuleNodes = computed<ModuleTreeNode[]>(() => {
  const q = moduleKeyword.value.trim().toLowerCase()
  if (q) {
    return moduleTreeNodes.value.filter((n) => n.path.toLowerCase().includes(q))
  }
  return moduleTreeNodes.value.filter((n) => {
    const parts = n.path.split('/')
    for (let i = 1; i < parts.length; i++) {
      if (collapsedModules.value.has(parts.slice(0, i).join('/'))) return false
    }
    return true
  })
})

const selectedModuleLabel = computed(() => {
  if (selectedModule.value === ALL_MODULES) return '全部模块'
  if (selectedModule.value === UNASSIGNED_MODULE) return '未归类'
  return selectedModule.value
})

// 按左侧所选模块先切片（需求 Tab 同时联动启用/归档视图）
const scopedRequirements = computed(() => sidebarRequirements.value.filter((r) => matchesModule(r, selectedModule.value)))
const scopedTestcases = computed(() => testcases.value.filter((c) => matchesModule(c, selectedModule.value)))
const scopedDefects = computed(() => defects.value.filter((d) => matchesModule(d, selectedModule.value)))

const currentKeyword = computed({
  get() {
    if (activeTab.value === 'testcases') return caseFilter.keyword
    if (activeTab.value === 'defects') return defectFilter.keyword
    return reqFilter.keyword
  },
  set(val: string) {
    if (activeTab.value === 'testcases') caseFilter.keyword = val
    else if (activeTab.value === 'defects') defectFilter.keyword = val
    else reqFilter.keyword = val
  },
})

const currentPage = computed({
  get: () => pages[activeTab.value],
  set: (v: number) => { pages[activeTab.value] = v },
})

const searchPlaceholder = computed(() => {
  if (activeTab.value === 'testcases') return '搜索用例编号、标题、标签或需求…'
  if (activeTab.value === 'defects') return '搜索缺陷编号、标题、指派人或单号…'
  return '搜索需求编号、标题或负责人…'
})

const contextAction = computed(() => {
  if (activeTab.value === 'testcases') return { label: '测试计划', to: `/plans/${projectId.value}` }
  if (activeTab.value === 'defects') return { label: '测试报告', to: `/report/${projectId.value}` }
  return { label: '追溯矩阵', to: `/matrix/${projectId.value}` }
})

const createActionLabel = computed(() => {
  if (activeTab.value === 'testcases') return '新建用例'
  if (activeTab.value === 'defects') return '手工提 BUG'
  return '新建需求'
})

// ---------- 当前模块 KPI 统计 ----------
const reqStats = computed(() => {
  const list = scopedRequirements.value
  const total = list.length
  const active = list.filter((r) => r.status === 'active').length
  const covered = list.filter((r) => (r.case_count || 0) > 0).length
  const totalCases = list.reduce((s, r) => s + (r.case_count || 0), 0)
  const totalDefects = list.reduce((s, r) => s + (r.defect_count || 0), 0)
  return {
    active,
    archived: total - active,
    covered,
    uncovered: total - covered,
    coverageRate: total ? Math.round((covered / total) * 100) : 0,
    totalCases,
    totalDefects,
  }
})

const caseStats = computed(() => {
  const list = scopedTestcases.value
  const total = list.length
  const withCode = list.filter((c) => c.has_code).length
  return {
    api: list.filter((c) => c.kind === 'api').length,
    ui: list.filter((c) => c.kind === 'ui').length,
    app: list.filter((c) => c.kind === 'app').length,
    needsReview: list.filter((c) => c.status === 'needs_review').length,
    withCode,
    codeRate: total ? Math.round((withCode / total) * 100) : 0,
    lastPassed: list.filter((c) => c.last_status === 'passed').length,
    lastFailed: list.filter((c) => c.last_status === 'failed' || c.last_status === 'error').length,
    neverRun: list.filter((c) => !c.last_status).length,
  }
})

const defectStats = computed(() => {
  const list = scopedDefects.value
  return {
    open: list.filter((d) => d.status !== 'closed').length,
    high: list.filter((d) => ['blocker', 'critical'].includes(d.severity)).length,
    active: list.filter((d) => ['new', 'assigned', 'fixing'].includes(d.status)).length,
    fixed: list.filter((d) => d.status === 'fixed').length,
    reopened: list.filter((d) => d.status === 'reopened').length,
    synced: list.filter((d) => !!d.external_id).length,
    triaged: list.filter((d) => !!d.has_ai_triage).length,
  }
})

const reqIterations = computed(() =>
  Array.from(new Set(scopedRequirements.value.map((r) => r.iteration).filter(Boolean))) as string[],
)
const caseOrigins = computed(() =>
  Array.from(new Set(['manual', 'discovery', 'rule', 'llm', ...testcases.value.map((c) => c.origin).filter(Boolean)])) as string[],
)
const defectSources = computed(() =>
  Array.from(new Set(['execution', 'manual', 'security', 'perf', 'fuzz', 'exploratory', 'taskcheck', ...defects.value.map((d) => d.source).filter(Boolean)])) as string[],
)

const isCaseFilterEmpty = computed(() =>
  !caseFilter.keyword && !caseFilter.kind && !caseFilter.priority && !caseFilter.status && !caseFilter.origin && !caseFilter.hasCode && !caseFilter.lastStatus,
)
const isDefectFilterEmpty = computed(() =>
  !defectFilter.keyword && !defectFilter.severity && !defectFilter.status && !defectFilter.source && !defectFilter.synced && !defectFilter.triaged,
)

// ---------- 过滤逻辑 ----------
const filteredRequirements = computed(() => {
  const q = reqFilter.keyword.trim().toLowerCase()
  return scopedRequirements.value.filter((r) => {
    if (q && ![r.code, r.title, r.owner, r.module].some((v) => String(v || '').toLowerCase().includes(q))) return false
    if (reqFilter.status && r.status !== reqFilter.status) return false
    if (reqFilter.coverage === 'covered' && !(r.case_count > 0)) return false
    if (reqFilter.coverage === 'uncovered' && r.case_count > 0) return false
    if (reqFilter.iteration && r.iteration !== reqFilter.iteration) return false
    return true
  })
})

const filteredTestcases = computed(() => {
  const q = caseFilter.keyword.trim().toLowerCase()
  return scopedTestcases.value.filter((c) => {
    if (q) {
      const hay = [c.code, c.title, c.module, ...(c.tags || []), ...(c.requirement_codes || []), c.maintainer].join(' ').toLowerCase()
      if (!hay.includes(q)) return false
    }
    if (caseFilter.kind && c.kind !== caseFilter.kind) return false
    if (caseFilter.priority && c.priority !== caseFilter.priority) return false
    if (caseFilter.status && c.status !== caseFilter.status) return false
    if (caseFilter.origin && c.origin !== caseFilter.origin) return false
    if (caseFilter.hasCode === 'yes' && !c.has_code) return false
    if (caseFilter.hasCode === 'no' && c.has_code) return false
    if (caseFilter.lastStatus === 'none' && c.last_status) return false
    if (caseFilter.lastStatus && caseFilter.lastStatus !== 'none' && c.last_status !== caseFilter.lastStatus) return false
    return true
  })
})

const filteredDefects = computed(() => {
  const q = defectFilter.keyword.trim().toLowerCase()
  return scopedDefects.value.filter((d) => {
    if (q) {
      const hay = [d.code, d.title, d.module, d.assignee, d.reporter, d.external_id].join(' ').toLowerCase()
      if (!hay.includes(q)) return false
    }
    if (defectFilter.severity === 'high' && !['blocker', 'critical'].includes(d.severity)) return false
    if (defectFilter.severity && defectFilter.severity !== 'high' && d.severity !== defectFilter.severity) return false
    if (defectFilter.status && d.status !== defectFilter.status) return false
    if (defectFilter.source && d.source !== defectFilter.source) return false
    if (defectFilter.synced === 'yes' && !d.external_id) return false
    if (defectFilter.synced === 'no' && d.external_id) return false
    if (defectFilter.triaged === 'yes' && !d.has_ai_triage) return false
    if (defectFilter.triaged === 'no' && d.has_ai_triage) return false
    return true
  })
})

const boardColumns = computed(() =>
  DEFECT_STATUS_OPTIONS.map((st) => ({
    ...st,
    items: filteredDefects.value.filter((d) => d.status === st.value),
  })),
)

const currentFiltered = computed<any[]>(() => {
  if (activeTab.value === 'testcases') return filteredTestcases.value
  if (activeTab.value === 'defects') return filteredDefects.value
  return filteredRequirements.value
})
const currentFilteredTotal = computed(() => currentFiltered.value.length)
const paged = computed(() =>
  currentFiltered.value.slice((currentPage.value - 1) * pageSize, currentPage.value * pageSize),
)
const pageStart = computed(() => (currentFilteredTotal.value ? (currentPage.value - 1) * pageSize + 1 : 0))
const pageEnd = computed(() => Math.min(currentPage.value * pageSize, currentFilteredTotal.value))

// ---------- KPI 点击切换与重置 ----------
function resetReqFilter() {
  const defaultStatus = reqGlobalStatusCounts.value.archived > 0 && reqGlobalStatusCounts.value.active > 0 ? 'active' : ''
  Object.assign(reqFilter, { keyword: '', status: defaultStatus, coverage: '', iteration: '' })
  selectedModule.value = ALL_MODULES
}
function toggleReqCoverage(val: string) {
  reqFilter.coverage = reqFilter.coverage === val ? '' : val
}
function resetCaseFilter() {
  Object.assign(caseFilter, { keyword: '', kind: '', priority: '', status: '', origin: '', hasCode: '', lastStatus: '' })
}
function toggleCaseStatus(val: string) {
  caseFilter.status = caseFilter.status === val ? '' : val
}
function toggleCaseHasCode(val: string) {
  caseFilter.hasCode = caseFilter.hasCode === val ? '' : val
}
function toggleCaseLastStatus(val: string) {
  caseFilter.lastStatus = caseFilter.lastStatus === val ? '' : val
}
function resetDefectFilter() {
  Object.assign(defectFilter, { keyword: '', severity: '', status: '', source: '', synced: '', triaged: '' })
}
function toggleDefectSeverity(val: string) {
  defectFilter.severity = defectFilter.severity === val ? '' : val
}
function toggleDefectStatus(val: string) {
  defectFilter.status = defectFilter.status === val ? '' : val
}
function toggleDefectSynced(val: string) {
  defectFilter.synced = defectFilter.synced === val ? '' : val
}

// ---------- 文案与样式映射 ----------
const reqStatus = (s: string) => (s === 'active' ? '启用' : '归档')
const caseStatus = (s: string) =>
  ({ draft: '草稿', active: '启用', needs_review: '待复核', disabled: '停用' } as any)[s] || s || '草稿'
const caseStatusType = (s: string) => {
  if (s === 'active') return 'success'
  if (s === 'needs_review') return 'warning'
  return 'info'
}
const kindLabel = (s: string) => ({ api: '接口', ui: 'UI', app: 'App', other: '其他' } as any)[s] || s || '—'
const priorityType = (p: string) => {
  if (p === 'P0') return 'danger'
  if (p === 'P1') return 'warning'
  if (p === 'P2') return 'primary'
  return 'info'
}
const originLabel = (o: string) =>
  ({ manual: '手工', discovery: '接口发现', rule: '规则生成', llm: 'AI 生成' } as any)[o] || o || '—'
const execResultLabel = (s: string) =>
  ({ passed: '通过', failed: '失败', error: '异常', skipped: '跳过' } as any)[s] || s
const execResultType = (s: string) => {
  if (s === 'passed') return 'success'
  if (s === 'failed' || s === 'error') return 'danger'
  return 'info'
}
const sourceLabel = (s: string) =>
  ({
    execution: '执行失败', manual: '手工', security: '安全扫描', perf: '性能压测',
    fuzz: 'Fuzz', exploratory: '探索式', taskcheck: '任务检查',
  } as any)[s] || s || '—'
const severityLabel = (s: string) =>
  ({ blocker: '阻断', critical: '严重', major: '一般', minor: '轻微' } as any)[s] || s || '—'
const severityType = (s: string) => (['blocker', 'critical'].includes(s) ? 'danger' : s === 'major' ? 'warning' : 'info')

// ---------- 双源深度挖掘 PRD & 平台内 PRD 预览 ----------
const reverse = ref<InstanceType<typeof ReverseRequirements> | null>(null)
const canGuide = computed(() =>
  activeTab.value === 'requirements' && dataReady.value && !loading.value && !loadError.value && projectCanWrite.value &&
  !!reverse.value?.statusKnown && !reverse.value?.checking && !reverse.value?.running,
)
const showStart = computed(() => canGuide.value && !requirements.value.length)
const nextStep = computed(() => canGuide.value ? nextRequirementStep(requirements.value, testcases.value) : null)
const pageModuleCount = computed(() => moduleCatalog.value.filter(m => m.kind === 'page').length)
const guideUnavailable = computed(() => {
  if (activeTab.value !== 'requirements' || !dataReady.value || loading.value || !projectCanWrite.value || reverse.value?.running) return ''
  if (!reverse.value?.statusKnown || reverse.value?.checking) return reverse.value?.checking
    ? '正在核对源码生成任务状态，其他需求工具仍可使用。'
    : '源码生成任务状态未确认，请重新检查。暂不推荐下一步，其他需求工具仍可使用。'
  if (requirements.value.length && !nextStep.value) return '当前版本关联或执行信息不完整，暂不能判断下一步。请刷新，确认前后端均已更新；也可手动使用需求工具。'
  return ''
})
async function refreshPage() {
  await Promise.all([loadAll(), reverse.value?.refresh()])
}
const browserWorkspaceOpen = ref(false)
const miningModalOpen = ref(false)
const prdDrawerOpen = ref(false)
const prdOpening = ref(false)
const prdPreviewState = reactive<{
  runId: number | null
  documentId: number | null
  title: string
  subtitle: string
}>({ runId: null, documentId: null, title: '', subtitle: '' })

function handlePreviewPrd(payload: { runId?: number; documentId?: number; title?: string; subtitle?: string }) {
  prdPreviewState.runId = payload.runId ?? null
  prdPreviewState.documentId = payload.documentId ?? null
  prdPreviewState.title = payload.title || '产品需求文档（PRD）预览'
  prdPreviewState.subtitle = payload.subtitle || ''
  prdDrawerOpen.value = true
}

async function openLatestPrd() {
  prdOpening.value = true
  try {
    const [runRes, docRes]: any[] = await Promise.all([
      api.listMiningRuns(projectId.value),
      api.listRequirementDocuments(projectId.value),
    ])
    const runs = Array.isArray(runRes?.runs) ? runRes.runs : []
    const syncedRun = runs.find((r: any) => r.status === 'done' && r.is_synced && (r.stats?.prd_chars || 0) > 0)
    if (syncedRun) {
      handlePreviewPrd({
        runId: syncedRun.id,
        title: `产品需求文档（PRD）· 挖掘任务 #${syncedRun.id}`,
        subtitle: `${syncedRun.stats?.modules_count || 0} 个业务模块 · ${syncedRun.synced_req_count || syncedRun.stats?.draft_requirements_count || 0} 条已同步需求 · ${syncedRun.stats?.prd_chars || 0} 字`,
      })
      return
    }
    const validDoc = (docRes?.documents || []).find((d: any) => (d.length || 0) > 0)
    if (validDoc) {
      handlePreviewPrd({
        documentId: validDoc.id,
        title: validDoc.title || `PRD 文档 #${validDoc.id}`,
        subtitle: `版本 ${validDoc.version_label || 'v1'} · ${validDoc.length || 0} 字`,
      })
      return
    }
    const draftRun = runs.find((r: any) => r.status === 'done' && (r.stats?.prd_chars || 0) > 0)
    if (draftRun) {
      handlePreviewPrd({
        runId: draftRun.id,
        title: `产品需求文档（PRD）· 挖掘任务 #${draftRun.id}`,
        subtitle: `草稿尚未入库 · ${draftRun.stats?.modules_count || 0} 个业务模块 · ${draftRun.stats?.draft_requirements_count || 0} 条需求`,
      })
      return
    }
    ElMessage.info('暂无可预览的文档。可在「需求工具」中选择「双源挖掘 PRD」生成草稿。')
  } catch (e: any) {
    ElMessage.error(e?.message || '加载 PRD 列表失败')
  } finally {
    prdOpening.value = false
  }
}

// ---------- 黑盒逆向发掘需求 ----------
const bbDialogOpen = ref(false)
const bbLoading = ref(false)
const bbUseLlm = ref(false)
const bbError = ref('')
const bbPreview = reactive<{ total_pages: number; total_apis: number; preview: any[] }>({
  total_pages: 0,
  total_apis: 0,
  preview: [],
})
const bbNewCount = computed(() => bbPreview.preview.filter((x) => !x.exists).length)

async function openBlackboxDiscover() {
  bbError.value = ''
  bbPreview.total_pages = 0
  bbPreview.total_apis = 0
  bbPreview.preview = []
  bbLoading.value = true
  try {
    const res: any = await api.discoverBlackboxRequirements(projectId.value, { dry_run: true })
    bbPreview.total_pages = res.total_pages || 0
    bbPreview.total_apis = res.total_apis || 0
    bbPreview.preview = Array.isArray(res.preview) ? res.preview : []
    bbDialogOpen.value = true
  } catch (e: any) {
    bbError.value = e?.message || '当前项目暂无可用于黑盒发掘的页面或接口资产'
    bbDialogOpen.value = true
  } finally {
    bbLoading.value = false
  }
}

async function confirmBlackboxDiscover() {
  bbLoading.value = true
  try {
    const res: any = await api.discoverBlackboxRequirements(projectId.value, {
      dry_run: false,
      use_llm: bbUseLlm.value,
    })
    ElMessage.success(
      `黑盒发掘完成：新增 ${res.created_count || 0} 条需求（跳过 ${res.skipped_count || 0} 条重复，模式：${res.mode === 'llm' ? 'AI 深化' : '规则提炼'}）`,
    )
    bbDialogOpen.value = false
    await loadAll()
  } catch (e: any) {
    ElMessage.error('黑盒发掘失败：' + (e?.message || e))
  } finally {
    bbLoading.value = false
  }
}

// ---------- 模块归类与新建模块 ----------
const modDialogOpen = ref(false)
const newModuleInput = ref('')
const newModuleKind = ref('manual')

function openAddModuleDialog() {
  if (!projectCanWrite.value) return
  newModuleInput.value =
    selectedModule.value !== ALL_MODULES && selectedModule.value !== UNASSIGNED_MODULE
      ? `${selectedModule.value}/`
      : ''
  newModuleKind.value='manual'
  modDialogOpen.value = true
}

async function confirmAddModule() {
  try {
  const clean = await saveCustomModule(newModuleInput.value,newModuleKind.value)
  if (!clean) return ElMessage.warning('请输入有效的模块名称')
  selectedModule.value = clean
  modDialogOpen.value = false
  ElMessage.success(`已添加模块「${clean}」`)
  } catch(e:any){ElMessage.error(e.message||'模块创建失败')}
}

async function renameSelectedModule(){
  const node=catalogByPath.value.get(selectedModule.value)
  if(!node)return
  try{
    const result=await ElMessageBox.prompt('修改模块名称，需求、用例、缺陷的模块ID保持不变','重命名',{inputValue:node.name})
    const renamed=await api.changeProductModules(projectId.value,{action:'rename',id:node.id,name:result.value})
    await loadAll();selectedModule.value=renamed.module.path
  }catch(e:any){if(e!=='cancel'&&e!=='close')ElMessage.error(e?.message||'重命名失败')}
}

async function changeRowModule(kind: 'requirement' | 'testcase' | 'defect', row: any, nextRaw: string) {
  const clean = normalizeModulePath(nextRaw || '')
  if (effectiveModule(row) === clean && (clean || !row.module)) return
  const key = `${kind}:${row.id}`
  moduleBusyKey.value = key
  try {
    if (clean&&!catalogByPath.value.has(clean)) await saveCustomModule(clean)
    const res: any = await api.setAssetModule(projectId.value, kind, row.id, clean, catalogByPath.value.get(clean)?.id)
    row.module = res.module || ''
    row.module_id=res.module_id
    ElMessage.success(`${row.code} 已归入「${row.module || '未归类'}」`)
  } catch (e: any) {
    ElMessage.error('归类失败：' + (e?.message || e))
  } finally {
    moduleBusyKey.value = ''
  }
}

// ---------- 抽屉预览 & 快捷状态流转 ----------
function previewEntity(type: EntityKind, row: any) {
  openEntityDrawer({ type, id: row.id, code: row.code, title: row.title, projectId: projectId.value }, router)
}

async function quickChangeDefectStatus(row: any, nextStatus: string) {
  if (!nextStatus || row.status === nextStatus) return
  statusBusyId.value = row.id
  try {
    await api.updateDefectStatus(row.id, nextStatus)
    row.status = nextStatus
    row.updated_at = new Date().toISOString()
    ElMessage.success(`${row.code} 状态已更新`)
  } catch (e: any) {
    ElMessage.error('更新状态失败：' + (e?.message || e))
  } finally {
    statusBusyId.value = null
  }
}

// ---------- 新建弹窗（自动带上当前左侧选中模块） ----------
const reqDialogOpen = ref(false)
const caseDialogOpen = ref(false)
const defectDialogOpen = ref(false)
const reqForm = reactive({ title: '', module: '', content: '', acceptance_criteria: '' })
const caseForm = reactive<{ title: string; module: string; kind: string; requirement_id: number | undefined; preconditions: string }>({
  title: '', module: '', kind: 'api', requirement_id: undefined, preconditions: '',
})
const defectForm = reactive({ title: '', module: '', severity: 'major', description: '', reproduce_steps: '' })

function defaultModuleForNew(): string {
  return selectedModule.value === ALL_MODULES || selectedModule.value === UNASSIGNED_MODULE ? '' : selectedModule.value
}

function followStep(action: Recommendation['action'], id?: number) {
  if (loading.value || !projectCanWrite.value || nextStep.value?.action !== action) return
  if (action === 'archive') {
    resetReqFilter()
    onReqStatusChange('archived')
    pages.requirements = 1
    return
  }
  if (action === 'plan') return router.push(`/plans/${projectId.value}`)
  if (action === 'report') return router.push(`/report/${projectId.value}`)
  if (!id || !nextStep.value.targets.some(row => row.id === id)) return
  if (action === 'review') return router.push(`/requirement/${id}#review`)
  if (action === 'links') return router.push(`/requirement/${id}`)
  if (action === 'create') {
    const req = requirements.value.find(row => row.id === id)
    if (req) openCaseDialog(req.id, effectiveModule(req) || req.module || '')
    return
  }
  return router.push(`/testcase/${id}`)
}

function openCaseDialog(requirementId: number | undefined, module: string) {
  Object.assign(caseForm, { title: '', module, kind: 'api', requirement_id: requirementId, preconditions: '' })
  caseDialogOpen.value = true
}

function openCreateDialog() {
  if (!projectCanWrite.value) return
  const mod = defaultModuleForNew()
  if (activeTab.value === 'testcases') {
    openCaseDialog(undefined, mod)
  } else if (activeTab.value === 'defects') {
    Object.assign(defectForm, { title: '', module: mod, severity: 'major', description: '', reproduce_steps: '' })
    defectDialogOpen.value = true
  } else {
    Object.assign(reqForm, { title: '', module: mod, content: '', acceptance_criteria: '' })
    reqDialogOpen.value = true
  }
}

async function submitCreateRequirement() {
  if (!projectCanWrite.value || createBusy.value) return
  if (!reqForm.title.trim()) return ElMessage.warning('请填写需求标题')
  createBusy.value = true
  try {
    if (reqForm.module&&!catalogByPath.value.has(reqForm.module)) await saveCustomModule(reqForm.module)
    const r = await api.createRequirement(projectId.value, reqForm)
    ElMessage.success(`已创建需求 ${r.code}`)
    reqDialogOpen.value = false
    await loadAll()
  } catch (e: any) {
    ElMessage.error('创建失败：' + (e?.message || e))
  } finally {
    createBusy.value = false
  }
}

async function submitCreateCase() {
  if (!projectCanWrite.value || createBusy.value) return
  if (!caseForm.title.trim()) return ElMessage.warning('请填写用例标题')
  if (activeTab.value === 'requirements' && !requirements.value.some(r => r.id === caseForm.requirement_id && r.status === 'active')) {
    return ElMessage.warning('该需求已不在启用列表，请刷新后重新选择')
  }
  createBusy.value = true
  try {
    if (caseForm.module&&!catalogByPath.value.has(caseForm.module)) await saveCustomModule(caseForm.module)
    const r = await api.createTestcase(projectId.value, caseForm)
    ElMessage.success(`已创建用例 ${r.code}`)
    caseDialogOpen.value = false
    await loadAll()
  } catch (e: any) {
    ElMessage.error('创建失败：' + (e?.message || e))
  } finally {
    createBusy.value = false
  }
}

async function submitCreateDefect() {
  if (!projectCanWrite.value || createBusy.value) return
  if (!defectForm.title.trim()) return ElMessage.warning('请填写缺陷标题')
  createBusy.value = true
  try {
    if (defectForm.module&&!catalogByPath.value.has(defectForm.module)) await saveCustomModule(defectForm.module)
    const r = await api.createDefect(projectId.value, defectForm)
    ElMessage.success(`已提交缺陷 ${r.code}`)
    defectDialogOpen.value = false
    await loadAll()
  } catch (e: any) {
    ElMessage.error('提交失败：' + (e?.message || e))
  } finally {
    createBusy.value = false
  }
}

// ---------- 数据加载 ----------
function requireRows(value: unknown, label: string): any[] {
  if (!Array.isArray(value) || value.some(r => !r || !Number.isInteger(r.id) || r.id <= 0)) {
    throw new Error(`${label}返回格式不完整，请刷新或更新后端`)
  }
  if (new Set(value.map(r => r.id)).size !== value.length) throw new Error(`${label}存在重复记录，请刷新`)
  return value
}

async function fetchAll(pid: number, kind: 'testcases' | 'defects') {
  const rows: any[] = [], seen = new Set<number>()
  const label = kind === 'testcases' ? '测试用例' : '缺陷'
  let offset = 0, total: number | undefined
  const fn = kind === 'testcases' ? api.listTestcases : api.listDefects
  for (let guard = 0; guard < 50; guard++) {
    const res: any = await fn(pid, { limit: 200, offset })
    const part = requireRows(res?.[kind], label)
    if (res.offset !== offset || !Number.isInteger(res.total) || res.total < 0 ||
        (total !== undefined && total !== res.total) || typeof res.has_more !== 'boolean' ||
        part.some(row => seen.has(row.id))) throw new Error(`${label}分页数据不一致，请刷新`)
    total = res.total
    part.forEach(row => seen.add(row.id))
    rows.push(...part)
    if (!res.has_more) {
      if (rows.length !== total) throw new Error(`${label}数据未完整加载，请刷新`)
      return rows
    }
    if (!part.length) throw new Error(`${label}分页无进展，请刷新`)
    offset += part.length
  }
  throw new Error(`${label}超过本次加载上限，暂不能判断项目完整进度`)
}

let loadEpoch = 0
async function loadAll() {
  const pid = projectId.value, n = ++loadEpoch
  if (!pid) return
  loading.value = true
  loadError.value = ''
  try {
    const [rq, tc, df, catalog] = await Promise.all([
      api.listRequirements(pid),
      fetchAll(pid, 'testcases'),
      fetchAll(pid, 'defects'),
      api.productModules(pid),
    ])
    if (pid !== projectId.value || n !== loadEpoch) return
    const reqRows = requireRows(rq?.requirements, '需求')
    const modules = requireRows(catalog?.modules, '业务模块')
    requirements.value = reqRows
    testcases.value = tc
    defects.value = df
    moduleCatalog.value = modules
    dataReady.value = true
    if (!cachedState.reqStatusTouched) {
      const hasActive = requirements.value.some((r) => r.status === 'active')
      const hasArchived = requirements.value.some((r) => r.status !== 'active')
      if (hasActive && hasArchived) reqFilter.status = 'active'
    }
  } catch (e: any) {
    if (pid === projectId.value && n === loadEpoch) {
      dataReady.value = false
      loadError.value = '数据加载失败：' + (e?.message || e)
    }
  } finally {
    if (pid === projectId.value && n === loadEpoch) loading.value = false
  }
}

function normalizeTab() {
  const raw = String(route.params.tab || '')
  if (!(TABS as string[]).includes(raw)) {
    router.replace(`/test-mgmt/${projectId.value}/requirements`)
  }
}

watch(reqFilter, () => { pages.requirements = 1 }, { deep: true })
watch(caseFilter, () => { pages.testcases = 1 }, { deep: true })
watch(defectFilter, () => { pages.defects = 1 }, { deep: true })
watch(projectId, () => {
  dataReady.value = false
  requirements.value = []
  testcases.value = []
  defects.value = []
  moduleCatalog.value = []
  normalizeTab()
  loadAll()
})
watch(() => route.params.tab, normalizeTab)
onMounted(() => { normalizeTab(); loadAll() })
</script>

<style scoped>
/* These workflow forms must not be clipped by the main area's stacking context. */
:global(.tm-form-dialog) { display:flex; flex-direction:column; max-height:calc(var(--app-vh, 100vh) - 40px); }
:global(.tm-form-dialog > .el-dialog__header), :global(.tm-form-dialog > .el-dialog__footer) { flex:none; }
:global(.tm-form-dialog > .el-dialog__body) { min-height:0; overflow:auto; overscroll-behavior:contain; }
.tm-page { min-width: 0; max-width: 100%; }
.tm-page :deep(.ph-actions .el-button) { margin-left: 0; }
.tm-page :deep(.ph) { margin-bottom: 16px; }
.tm-alert { margin-bottom: 12px; border-radius: 11px; }

.tm-tab-shell {
  padding: 2px 18px 0;
  margin-bottom: 12px;
}
.tm-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.tm-tabs :deep(.el-tabs__nav-wrap::after) { display: none; }

.tm-split {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}

.tm-split.tm-first { grid-template-columns: minmax(0, 1fr); }

/* 左侧功能模块树 */
.tm-mod-side {
  padding: 12px;
  position: sticky;
  top: 0;
}
.mod-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 2px 8px;
}
.mod-title { font-size: 13px; font-weight: 700; color: var(--ink); }
.mod-search { margin-bottom: 8px; }
.mod-list { display: flex; flex-direction: column; gap: 2px; max-height: 62vh; overflow-y: auto; }
.mod-sep { height: 1px; background: var(--line-soft); margin: 6px 4px; }

.mod-node,
.mod-tree-row {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-height: 32px;
  padding: 4px 8px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-2);
  font-size: 12.5px;
  font-family: inherit;
  cursor: pointer;
  text-align: left;
  box-sizing: border-box;
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease);
}
.mod-node:hover,
.mod-tree-row:hover {
  background: var(--fill-2);
  color: var(--ink);
}
.mod-node.on,
.mod-tree-row.on {
  background: var(--brand-grad-soft);
  color: var(--brand-ink);
  font-weight: 650;
  border-color: color-mix(in srgb, var(--brand) 28%, transparent);
}
.mod-caret {
  border: none;
  background: transparent;
  color: var(--ink-3);
  padding: 0;
  width: 14px;
  height: 14px;
  display: grid;
  place-items: center;
  cursor: pointer;
  flex-shrink: 0;
}
.mod-caret .el-icon { font-size: 11px; transition: transform .16s ease; }
.mod-caret .el-icon.open { transform: rotate(90deg); }
.mod-caret-spacer { width: 14px; flex-shrink: 0; }
.mod-ico { font-size: 13px; color: var(--ink-3); flex-shrink: 0; }
.mod-tree-row.on .mod-ico { color: var(--brand-ink); }
.mod-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mod-count {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--fill-2);
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}
.mod-node.on .mod-count,
.mod-tree-row.on .mod-count {
  background: color-mix(in srgb, var(--brand) 18%, transparent);
  color: var(--brand-ink);
}
.mod-empty {
  margin: 8px 4px 2px;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--ink-3);
}

/* 右侧内容区 */
.tm-mod-main { min-width: 0; display: flex; flex-direction: column; gap: 12px; }

.tm-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.kpi-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  padding: 12px 14px;
  border-radius: var(--r-lg);
  border: 1px solid var(--line-soft);
  background: var(--surface);
  color: var(--ink);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease), transform var(--dur-fast) var(--ease-out), box-shadow var(--dur-fast) var(--ease);
}
div.kpi-card { cursor: default; }
button.kpi-card:hover {
  border-color: color-mix(in srgb, var(--brand) 38%, transparent);
  transform: translateY(-1px);
  box-shadow: var(--shadow-xs);
}
.kpi-card.on {
  border-color: color-mix(in srgb, var(--brand) 55%, transparent);
  background: var(--brand-grad-soft);
}
.kpi-label { font-size: 11.5px; color: var(--ink-3); font-weight: 600; }
.kpi-val { font-size: 22px; line-height: 1.15; font-weight: 780; font-variant-numeric: tabular-nums; letter-spacing: -.03em; }
.kpi-card.ok .kpi-val { color: var(--ok-ink); }
.kpi-card.warn .kpi-val { color: var(--warn-ink); }
.kpi-card.danger .kpi-val { color: var(--danger-ink); }
.kpi-sub { font-size: 11px; color: var(--ink-3); }

.tm-card { padding: 14px 16px 16px; min-width: 0; }
.tm-scope-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line-soft);
  flex-wrap: wrap;
}
.scope-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink);
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--fill-2);
  border: 1px solid var(--line-soft);
}
.tm-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 0;
  margin-bottom: 4px;
  border-bottom: 1px solid var(--line-soft);
  font-size: 12px;
  color: var(--ink-3);
}
.tm-count b { color: var(--ink); font-variant-numeric: tabular-nums; }
.tm-spacer { flex: 1; }
.tm-num-danger { color: var(--danger-ink); font-weight: 700; }
.tm-codes { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; color: var(--ink-2); }
.tm-mini-tag { margin-right: 4px; }
.tm-status-select { width: 96px; }

.tm-board {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
  gap: 10px;
  margin-top: 10px;
  overflow-x: auto;
}
.board-col {
  display: flex;
  flex-direction: column;
  min-height: 220px;
  border-radius: var(--r-md);
  border: 1px solid var(--line-soft);
  background: var(--fill-2);
  padding: 8px;
}
.board-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 6px 8px;
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
}
.board-count {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--surface);
  border: 1px solid var(--line-soft);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.board-body { display: flex; flex-direction: column; gap: 8px; flex: 1; }
.board-card {
  padding: 10px;
  border-radius: var(--r-sm);
  border: 1px solid var(--line-soft);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.bc-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.bc-title { font-size: 12.5px; line-height: 1.45; color: var(--ink); cursor: pointer; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.bc-title:hover { color: var(--brand-ink); }
.bc-meta { display: flex; justify-content: space-between; font-size: 11px; color: var(--ink-3); }
.board-empty { font-size: 11.5px; color: var(--ink-3); text-align: center; padding: 20px 0; }

.tm-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding-top: 14px; font-size: 12px;
}
.bb-tip { margin: 0 0 12px; font-size: 12.5px; line-height: 1.55; color: var(--ink-2); }
.bb-opts { margin-top: 12px; }
@media (max-width: 1120px) {
  .tm-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 860px) {
  .tm-split { grid-template-columns: 1fr; }
  .tm-mod-side { position: static; }
  .tm-foot { flex-direction: column; align-items: flex-start; }
}
</style>
