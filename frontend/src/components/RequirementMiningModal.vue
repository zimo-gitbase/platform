<template>
  <el-dialog
    v-model="visible"
    title="双源深度需求挖掘 & PRD 逆向工作台"
    width="1040px"
    top="4vh"
    :close-on-click-modal="false"
    data-testid="mining-modal"
    class="mining-dialog"
  >
    <el-tabs v-model="subTab" class="mining-tabs">
      <!-- 1. 仓库与运行时配置 -->
      <el-tab-pane label="1. 数据源与启动" name="sources">
        <div class="m-section-head">
          <div>
            <b>代码仓库源（任意技术栈）</b>
            <span class="m-sub">支持前后端分离多仓或全栈单仓；支持本地目录与 GitHub 仓库（私人仓库 Token 加密存储、永不明文回显）</span>
          </div>
          <el-button size="small" type="primary" plain @click="openAddSource" data-testid="mining-add-source-btn">
            添加仓库源
          </el-button>
        </div>

        <el-table :data="sources" size="small" stripe empty-text="暂未配置代码仓库，可点上方「添加仓库源」，或仅填运行界面地址执行黑盒探索">
          <el-table-column prop="name" label="名称" width="120" />
          <el-table-column label="角色" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="row.role === 'frontend' ? 'primary' : row.role === 'backend' ? 'success' : 'info'" effect="plain">
                {{ roleLabel(row.role) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="84">
            <template #default="{ row }">{{ row.source_type === 'github' ? 'GitHub' : '本地目录' }}</template>
          </el-table-column>
          <el-table-column label="地址 / 路径" min-width="240" show-overflow-tooltip>
            <template #default="{ row }">
              <code>{{ row.source_type === 'github' ? row.repo_url : row.local_path }}</code>
              <span v-if="row.subpath" class="m-dim"> /{{ row.subpath }}</span>
            </template>
          </el-table-column>
          <el-table-column label="凭据 / 分支" width="140">
            <template #default="{ row }">
              <span v-if="row.branch" class="m-dim">{{ row.branch }}</span>
              <el-tag v-if="row.has_token" size="small" type="warning" effect="plain" style="margin-left:4px;">PAT</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="Commit" width="88">
            <template #default="{ row }"><code>{{ row.last_commit_sha || '—' }}</code></template>
          </el-table-column>
          <el-table-column label="操作" width="136" align="right">
            <template #default="{ row }">
              <el-button size="small" link type="primary" :loading="testingId === row.id" @click="testSource(row)">测连</el-button>
              <el-button size="small" link type="danger" @click="removeSource(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>

        <el-divider />

        <el-form label-position="top" class="m-run-form">
          <p>仅限授权测试环境。默认跟随同源链接和页签，拦截写请求与重定向。仅在填写登录信息后允许登录阶段的同源 POST。请确认读取接口没有副作用。</p>
          <div class="m-grid-2">
            <el-form-item label="运行界面地址（可选，用于与源码进行前后端+运行时三方交叉映证）">
              <el-input v-model="runForm.runtime_url" placeholder="例如：http://127.0.0.1:8840" clearable data-testid="mining-runtime-url" />
            </el-form-item>
            <el-form-item label="探索规模（页数 / 点击深度）">
              <div class="m-inline">
                <el-input-number v-model="runForm.max_pages" :min="1" :max="40" size="small" />
                <span class="m-dim">页</span>
                <el-input-number v-model="runForm.max_depth" :min="0" :max="4" size="small" />
                <span class="m-dim">层</span>
              </div>
            </el-form-item>
          </div>
          <div class="m-grid-2">
            <el-form-item label="自动登录账号（可选，密码仅本次内存传递不落库）">
              <el-input v-model="runForm.login_username" placeholder="留空表示游客探索" clearable />
            </el-form-item>
            <el-form-item label="自动登录密码">
              <el-input v-model="runForm.login_password" type="password" show-password placeholder="仅本次任务使用，不存储" />
            </el-form-item>
          </div>
          <div class="m-checks">
            <el-checkbox v-model="runForm.probe_auth">执行安全只读未登录鉴权探针（仅 GET 非破坏性端点）</el-checkbox>
            <el-checkbox v-model="runForm.use_llm">允许把标题、候选正文摘要及证据编号发送给配置的模型，首批最多 8 条，仅生成待复核问题</el-checkbox>
            <el-checkbox v-model="runForm.use_semantic_llm" data-testid="mining-semantic-consent">启用模型业务语义推断（将筛选后的事实类型、字段符号、条件类型、状态码和匿名动作/状态变化摘要发送至已配置模型；不发送源码原文或实际请求/响应值，结果仅供复核）</el-checkbox>
            <el-checkbox v-model="runForm.include_unconfirmed">包含单源线索、条件分支与差异项</el-checkbox>
            <el-checkbox v-model="runForm.force_refresh_repos">强制重新浅克隆 GitHub 缓存</el-checkbox>
          </div>
        </el-form>

        <div class="m-launch-bar">
          <el-button type="primary" :loading="starting" :disabled="!sources.length && !runForm.runtime_url" data-testid="mining-start-btn" @click="startRun">
            开始双源深度挖掘并生成 PRD
          </el-button>
          <span class="m-dim" v-if="activeRun && (activeRun.status === 'running' || activeRun.status === 'pending')">
            当前任务 #{{ activeRun.id }} 进行中：{{ activeRun.stage }}（{{ activeRun.progress }}%）
          </span>
        </div>
      </el-tab-pane>

      <!-- 2. 进度与历史 -->
      <el-tab-pane label="2. 运行进度与历史" name="runs">
        <div v-if="activeRun" class="m-active-card">
          <div class="m-active-head">
            <div>
              <b>任务 #{{ activeRun.id }}</b>
              <el-tag size="small" :type="runStatusType(activeRun.status)" style="margin-left:8px;">{{ activeRun.status }}</el-tag>
              <span class="m-dim" style="margin-left:8px;">{{ activeRun.stage }}</span>
            </div>
            <div class="m-inline">
              <el-button
                v-if="activeRun.status === 'done'"
                size="small"
                type="primary"
                data-testid="mining-active-preview-prd"
                @click="openPrdForRun(activeRun)"
              >预览 PRD</el-button>
              <el-button v-if="activeRun.status === 'running' || activeRun.status === 'pending'" size="small" type="danger" plain @click="cancelRun">取消任务</el-button>
              <el-button size="small" @click="refreshRuns">刷新</el-button>
            </div>
          </div>
          <el-progress :percentage="activeRun.progress || 0" :status="activeRun.status === 'error' ? 'exception' : activeRun.status === 'done' ? 'success' : undefined" />
          <el-alert v-if="activeRun.error" type="error" :closable="false" :title="activeRun.error" style="margin-top:8px;" />
          <div v-if="activeRun.stats && Object.keys(activeRun.stats).length" class="m-kpi-strip">
            <div class="m-kpi"><span>扫描文件</span><b>{{ activeRun.stats.scanned_files || 0 }}</b></div>
            <div class="m-kpi"><span>后端路由</span><b>{{ activeRun.stats.backend_routes || 0 }}</b></div>
            <div class="m-kpi"><span>前端调用</span><b>{{ activeRun.stats.frontend_calls || 0 }}</b></div>
            <div class="m-kpi"><span>数据实体</span><b>{{ activeRun.stats.db_models || 0 }}</b></div>
            <div class="m-kpi"><span>接口来源匹配率</span><b>{{ activeRun.stats.alignment_rate || 0 }}%</b></div>
            <div class="m-kpi"><span>模块 / 需求</span><b>{{ activeRun.stats.modules_count || 0 }} / {{ activeRun.stats.draft_requirements_count || 0 }}</b></div>
          </div>
        </div>

        <el-table :data="runs" size="small" stripe max-height="240" @row-click="selectRun" class="m-runs-table">
          <el-table-column prop="id" label="ID" width="60" />
          <el-table-column label="状态" width="90">
            <template #default="{ row }"><el-tag size="small" :type="runStatusType(row.status)">{{ row.status }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="stage" label="阶段说明" min-width="220" show-overflow-tooltip />
          <el-table-column label="接口来源匹配率" width="84">
            <template #default="{ row }">{{ row.stats?.alignment_rate ?? '—' }}%</template>
          </el-table-column>
          <el-table-column label="需求数" width="80">
            <template #default="{ row }">{{ row.stats?.draft_requirements_count ?? 0 }}</template>
          </el-table-column>
          <el-table-column label="同步" width="84">
            <template #default="{ row }">
              <el-tag v-if="row.status === 'done'" size="small" :type="row.is_synced ? 'success' : 'warning'" effect="plain">
                {{ row.is_synced ? '已入库' : '未入库' }}
              </el-tag>
              <span v-else class="m-dim">—</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="168" align="right">
            <template #default="{ row }">
              <el-button size="small" link type="primary" @click.stop="selectRun(row)">查看</el-button>
              <el-button v-if="row.status === 'done'" size="small" link type="success" @click.stop="openPrdForRun(row)">预览PRD</el-button>
              <el-button v-if="row.status === 'done'" size="small" link @click.stop="downloadMiningPrd(row.id)">下载</el-button>
            </template>
          </el-table-column>
        </el-table>

        <div v-if="documents.length" style="margin-top:12px;">
          <b style="font-size:12.5px;">已归档 PRD 文档版本</b>
          <el-table :data="documents" size="small" stripe max-height="160" style="margin-top:6px;">
            <el-table-column prop="version_label" label="版本" width="110" />
            <el-table-column prop="title" label="标题" min-width="240" show-overflow-tooltip />
            <el-table-column prop="length" label="字符数" width="90" />
            <el-table-column label="操作" width="128" align="right">
              <template #default="{ row }">
                <el-button size="small" link type="success" :disabled="!row.length" @click="openPrdForDoc(row)">预览</el-button>
                <el-button size="small" link type="primary" :disabled="!row.length" @click="downloadRequirementDocument(row.id)">.md</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>

      <!-- 3. 前后端交叉映证矩阵 -->
      <el-tab-pane label="3. 前后端交叉映证" name="cross" :disabled="!activeRun || activeRun.status !== 'done'">
        <div class="m-kpi-strip" v-if="crossSummary">
          <div class="m-kpi"><span>总接口</span><b>{{ crossSummary.total_endpoints || 0 }}</b></div>
          <div class="m-kpi ok"><span>三方匹配</span><b>{{ crossSummary.verified_triple || 0 }}</b></div>
          <div class="m-kpi"><span>静态来源匹配</span><b>{{ crossSummary.verified_fe_be || 0 }}</b></div>
          <div class="m-kpi warn"><span>仅后端</span><b>{{ crossSummary.backend_only || 0 }}</b></div>
          <div class="m-kpi warn"><span>仅前端</span><b>{{ crossSummary.frontend_only || 0 }}</b></div>
          <div class="m-kpi danger"><span>差异告警</span><b>{{ crossSummary.mismatch_count || 0 }}</b></div>
        </div>
        <div class="m-filter-row">
          <el-radio-group v-model="crossFilter" size="small">
            <el-radio-button value="all">全部</el-radio-button>
            <el-radio-button value="verified_triple">三方匹配</el-radio-button>
            <el-radio-button value="verified_fe_be">静态来源匹配</el-radio-button>
            <el-radio-button value="backend_only">仅后端</el-radio-button>
            <el-radio-button value="frontend_only">仅前端</el-radio-button>
            <el-radio-button value="runtime_only">仅运行时</el-radio-button>
            <el-radio-button value="incomplete">证据不足</el-radio-button>
            <el-radio-button value="mismatch">差异告警</el-radio-button>
          </el-radio-group>
        </div>
        <el-table :data="filteredEndpoints" size="small" stripe max-height="360">
          <el-table-column prop="path" label="归一化端点 / 表 / 命令" min-width="200" show-overflow-tooltip>
            <template #default="{ row }"><code>{{ row.method }} {{ row.path }}</code></template>
          </el-table-column>
          <el-table-column label="映证状态" width="136">
            <template #default="{ row }">
              <el-tag size="small" :type="crossStatusType(row.status)" effect="light">{{ crossStatusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="前端方法" width="90">
            <template #default="{ row }">{{ (row.fe_methods || []).join('/') || '—' }}</template>
          </el-table-column>
          <el-table-column label="后端方法" width="90">
            <template #default="{ row }">{{ (row.be_methods || []).join('/') || '—' }}</template>
          </el-table-column>
          <el-table-column label="运行时状态码" width="100">
            <template #default="{ row }">{{ (row.rt_statuses || []).join(',') || '—' }}</template>
          </el-table-column>
          <el-table-column label="差异 / 风险" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">{{ (row.issues || []).join('；') || '—' }}</template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane v-if="activeRun?.cross_verify_report?.fact_index" label="证据与缺口" name="facts">
        <DiscoveryFacts :key="activeRun.id" :index="activeRun.cross_verify_report.fact_index" :drafts="activeRun.draft_requirements" />
      </el-tab-pane>

      <!-- 4. 原子需求预览 & 完整 PRD -->
      <el-tab-pane label="4. 需求预览与完整 PRD" name="prd" :disabled="!activeRun || activeRun.status !== 'done'">
        <p>候选需求需业务复核。来源匹配仅表明存在相关记录，不能证明功能正确或测试通过。</p>
        <p v-if="activeRun?.stats?.synced_req_count">
          此任务已累计关联 {{ activeRun.stats.synced_req_count }} 条，已入库文档可在文档历史中查看。此处保留完整草稿。
        </p>
        <section v-if="semanticStats" class="m-inline" data-testid="mining-semantic-summary" style="flex-wrap:wrap">
          <el-tag size="small" type="warning">业务语义假设 · 需独立验证</el-tag>
          <span>{{ semanticStats.message || '请展开候选查看依据与尚待验证的问题。' }}</span>
          <small>模型假设不可直接入库，请核对后手动创建需求。</small>
        </section>
        <section v-if="suggestions" class="m-inline" style="flex-wrap:wrap">
          <span>模型辅助 · 已尝试 {{ suggestions.attempts }} 批 · 问题 {{ suggestions.accepted }} 条 · 未处理 {{ suggestions.pending }} 条 · 未采纳 {{ suggestions.rejected }} 条 · 无证据跳过 {{ suggestions.unsupported }} 条</span>
          <el-button size="small" v-if="suggestions.pending || suggestions.rejected"
            :loading="suggesting" @click="continueSuggestions">
            {{ suggestions.pending ? '继续处理' : '重试未采纳项' }}（最多 {{ suggestions.batch_size }} 条）
          </el-button>
          <small>{{ suggestions.message }}</small>
        </section>
        <div class="m-prd-toolbar">
          <el-radio-group v-model="prdViewMode" size="small">
            <el-radio-button value="markdown">完整草稿（{{ activeRun?.prd_total_chars || 0 }} 字）</el-radio-button>
            <el-radio-button value="reqs">需求条目清单（{{ (activeRun?.draft_requirements || []).length }}）</el-radio-button>
          </el-radio-group>
          <div class="m-inline" style="flex-wrap: wrap;">
            <el-checkbox v-model="applyOnlyConfirmed" size="small">仅入库多源匹配且无冲突项</el-checkbox>
            <small>在清单中勾选入库项。表头只选本页，跨页保留选择。</small>
            <el-button size="small" @click="openPrdForRun(activeRun)">全屏阅读</el-button>
            <el-button size="small" @click="downloadMiningPrd(activeRun!.id)">下载 (.md)</el-button>
            <el-button size="small" type="primary" :loading="applying" :disabled="!selectedKeys.length" data-testid="mining-apply-btn" @click="applyRun">
              入库已选 {{ selectedKeys.length }} 条
            </el-button>
          </div>
        </div>

        <el-table
          v-show="prdViewMode === 'reqs'"
          :key="selectionSession"
          row-key="origin_key"
          :data="pagedDrafts"
          data-testid="mining-drafts"
          size="small"
          stripe
          max-height="380"
          @selection-change="onSelectionChange"
        >
          <el-table-column type="selection" width="42" :reserve-selection="true" :selectable="canSelectDraft" />
          <el-table-column type="expand">
            <template #default="{row}">
              <section style="padding:6px 40px;white-space:pre-wrap;overflow-wrap:anywhere">
                <b>{{ row.review_state === 'inference' ? '推断需求' : row.review_state === 'conflict' ? '存在差异' : '未验证假设' }}</b>
                <p v-for="(note,i) in row.review_notes" :key="i">
                  {{ note.message }} · {{ note.fact_ids.join('、') }}
                </p>
                <p v-if="row.candidate_origin === 'model_hypothesis'"><b>模型业务假设 · 尚未独立证实，不可直接入库。</b></p>
                <p v-if="row.model_note">模型提出的待复核问题（未写入验收标准） · {{ row.model_note.question }} · {{ row.model_note.fact_id }}</p>
                <p>{{ row.content }}</p>
                <p>{{ row.acceptance_criteria }}</p>
                <p>关联证据 {{ row.fact_ids?.join('、') || '未建立关联' }}</p>
              </section>
            </template>
          </el-table-column>
          <el-table-column label="关联编号" width="108">
            <template #default="{ row }">{{ activeRun?.stats?.code_map?.[row.origin_key] || '未关联' }}</template>
          </el-table-column>
          <el-table-column label="来源范围" width="130">
            <template #default="{ row }">{{ crossStatusLabel(row.cross_status) }}</template>
          </el-table-column>
          <el-table-column prop="module" label="模块" width="140" show-overflow-tooltip />
          <el-table-column prop="title" label="需求标题" min-width="230" show-overflow-tooltip />
          <el-table-column label="复核" width="98">
            <template #default="{ row }">
              <el-tag :type="row.review_state === 'conflict' ? 'danger' : 'info'" size="small">
                {{ row.candidate_origin === 'model_hypothesis' ? '模型假设' : row.review_state === 'conflict' ? '存在差异' : row.review_state === 'inference' ? '推断需求' : '待核实' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="66">
            <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.category || 'FR' }}</el-tag></template>
          </el-table-column>
          <el-table-column label="置信度" width="76">
            <template #default="{ row }">
              <el-tag size="small" :type="row.confidence === 'high' ? 'success' : row.confidence === 'low' ? 'danger' : 'warning'">
                {{ row.confidence === 'high' ? '高' : row.confidence === 'low' ? '低' : '中' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="证据数" width="68" align="center">
            <template #default="{ row }">{{ (row.fact_ids || row.evidences || []).length }}</template>
          </el-table-column>
          <el-table-column label="待澄清" width="68" align="center">
            <template #default="{ row }">{{ (row.open_questions || []).length }}</template>
          </el-table-column>
        </el-table>

        <el-pagination v-if="prdViewMode === 'reqs'" v-model:current-page="draftPage"
          :page-size="pageSize" :total="activeRun?.draft_requirements?.length || 0"
          layout="total, prev, pager, next" />
        <div v-else class="m-prd-reader-box">
          <PrdMarkdownView :content="fullPrdMarkdown || activeRun?.prd_preview || ''" />
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 添加仓库源子弹窗 -->
    <el-dialog v-model="addOpen" title="添加代码仓库源" width="520px" append-to-body>
      <el-form label-position="top">
        <el-form-item label="仓库角色（用于前后端相互映证）">
          <el-radio-group v-model="srcForm.role">
            <el-radio-button value="fullstack">全栈 / 单仓</el-radio-button>
            <el-radio-button value="frontend">前端仓库</el-radio-button>
            <el-radio-button value="backend">后端仓库</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="来源类型">
          <el-radio-group v-model="srcForm.source_type">
            <el-radio-button value="local">本地电脑目录</el-radio-button>
            <el-radio-button value="github">GitHub 仓库（含私有）</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="名称（可选）">
          <el-input v-model="srcForm.name" placeholder="例如：Web 前端 / 后端 API" />
        </el-form-item>
        <el-form-item v-if="srcForm.source_type === 'local'" label="本地目录绝对路径" required>
          <el-input v-model="srcForm.local_path" placeholder="例如：/workspace/project" data-testid="src-local-path" />
        </el-form-item>
        <template v-else>
          <el-form-item label="GitHub 仓库地址（HTTPS 或 git@github.com:...）" required>
            <el-input v-model="srcForm.repo_url" placeholder="https://github.com/owner/repo.git" data-testid="src-repo-url" />
          </el-form-item>
          <el-form-item label="GitHub Personal Access Token（私有仓库必填，加密保存）">
            <el-input v-model="srcForm.access_token" type="password" show-password placeholder="ghp_... / github_pat_...（仅需 Contents: Read）" />
          </el-form-item>
        </template>
        <div class="m-grid-2">
          <el-form-item label="分支（可选，默认仓库默认分支）">
            <el-input v-model="srcForm.branch" placeholder="main" />
          </el-form-item>
          <el-form-item label="子目录（可选，用于 monorepo）">
            <el-input v-model="srcForm.subpath" placeholder="例如：packages/web" />
          </el-form-item>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="addOpen = false">取消</el-button>
        <el-button type="primary" :loading="savingSrc" data-testid="src-save-btn" @click="saveSource">保存仓库源</el-button>
      </template>
    </el-dialog>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, downloadMiningPrd, downloadRequirementDocument } from '../api'
import DiscoveryFacts from './DiscoveryFacts.vue'
import PrdMarkdownView from './PrdMarkdownView.vue'

const props = defineProps<{ modelValue: boolean; projectId: number }>()
const emit = defineEmits<{
  (e: 'update:modelValue', v: boolean): void
  (e: 'applied'): void
  (e: 'preview-prd', payload: { runId?: number; documentId?: number; title?: string; subtitle?: string }): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

const subTab = ref('sources')
const sources = ref<any[]>([])
const runs = ref<any[]>([])
const documents = ref<any[]>([])
const activeRun = ref<any>(null)
const testingId = ref<number | null>(null)
const starting = ref(false)
const applying = ref(false)
const suggesting = ref(false)
const suggestions = computed(() => activeRun.value?.stats?.suggestions)
const semanticStats = computed(() => activeRun.value?.stats?.semantic_discovery)
function canSelectDraft(row: any) { return row.candidate_origin !== "model_hypothesis" }
async function continueSuggestions() {
  if (!activeRun.value || suggesting.value) return
  suggesting.value = true
  try {
    await api.continueMiningSuggestions(activeRun.value.id)
    await refreshRuns()
  } catch(e: any) {
    ElMessage.error(e?.message || '读取模型建议失败，请刷新任务进度')
  } finally {
    suggesting.value = false
  }
}
const crossFilter = ref('all')
const prdViewMode = ref<'reqs' | 'markdown'>('reqs')
const fullPrdMarkdown = ref('')
const selectedKeys = ref<string[]>([])
const pageSize = 30
const draftPage = ref(1)
const selectionSession = ref(0)
const pagedDrafts = computed(() => (activeRun.value?.draft_requirements || [])
  .slice((draftPage.value - 1) * pageSize, draftPage.value * pageSize))
function resetSelection() {
  selectedKeys.value = []
  draftPage.value = 1
  selectionSession.value++
}
const applyOnlyConfirmed = ref(false)

const addOpen = ref(false)
const savingSrc = ref(false)
const srcForm = reactive({
  name: '',
  role: 'fullstack',
  source_type: 'local',
  local_path: '',
  repo_url: '',
  branch: '',
  subpath: '',
  access_token: '',
})

const runForm = reactive({
  runtime_url: '',
  max_pages: 12,
  max_depth: 2,
  login_username: '',
  login_password: '',
  probe_auth: false,
  use_llm: false,
  use_semantic_llm: false,
  include_unconfirmed: true,
  force_refresh_repos: false,
})

let pollTimer: number | null = null
function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

const crossSummary = computed(() => activeRun.value?.cross_verify_report?.summary || null)
const filteredEndpoints = computed(() => {
  const list = activeRun.value?.cross_verify_report?.endpoints || []
  if (crossFilter.value === 'all') return list
  if (crossFilter.value === 'mismatch') return list.filter((e: any) => (e.issues || []).length > 0)
  return list.filter((e: any) => e.status === crossFilter.value)
})

function roleLabel(r: string) {
  return ({ frontend: '前端', backend: '后端', fullstack: '全栈' } as Record<string, string>)[r] || r
}
function runStatusType(s: string) {
  return ({ done: 'success', running: 'warning', pending: 'info', error: 'danger', cancelled: 'info' } as Record<string, string>)[s] || 'info'
}
function crossStatusLabel(s: string) {
  return ({
    verified_triple: '三方匹配',
    verified_fe_be: '静态来源匹配',
    verified_be_runtime: 'BE+运行时',
    verified_fe_runtime: 'FE+运行时',
    conflict: '存在差异',
    incomplete: '证据不足',
    schema_only: '仅数据结构',
    backend_only: '仅后端',
    frontend_only: '仅前端',
    runtime_only: '仅运行时',
  } as Record<string, string>)[s] || s
}
function crossStatusType(s: string) {
  if (s === 'conflict') return 'danger'
  if (s === 'verified_triple') return 'primary'
  if (s === 'verified_fe_be' || s === 'verified_be_runtime' || s === 'verified_fe_runtime') return 'primary'
  return 'warning'
}

function openAddSource() {
  Object.assign(srcForm, {
    name: '', role: 'fullstack', source_type: 'local', local_path: '', repo_url: '', branch: '', subpath: '', access_token: '',
  })
  addOpen.value = true
}

async function loadAll() {
  if (!props.projectId) return
  try {
    const [srcRes, runRes, docRes] = await Promise.all([
      api.listRepoSources(props.projectId),
      api.listMiningRuns(props.projectId),
      api.listRequirementDocuments(props.projectId),
    ])
    sources.value = srcRes.sources || []
    runs.value = runRes.runs || []
    documents.value = docRes.documents || []
    if (!activeRun.value && runs.value.length) {
      await selectRun(runs.value[0])
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '加载挖掘配置失败')
  }
}

async function refreshRuns() {
  const [runRes, docRes] = await Promise.all([
    api.listMiningRuns(props.projectId),
    api.listRequirementDocuments(props.projectId),
  ])
  runs.value = runRes.runs || []
  documents.value = docRes.documents || []
  if (activeRun.value) {
    const prevStatus = activeRun.value.status
    const detail = await api.miningRunDetail(activeRun.value.id)
    activeRun.value = detail
    if (detail.status === 'done' && prevStatus !== 'done') {
      // Show reviewable rows first. Full Markdown (including diagrams) is
      // expensive and should only be requested by an explicit view choice.
      prdViewMode.value = 'reqs'
      subTab.value = 'prd'
    }
    if (detail.status !== 'running' && detail.status !== 'pending') {
      stopPolling()
    }
  }
}

async function loadFullPrd(runId: number) {
  try {
    const res: any = await api.miningRunPrd(runId)
    if (activeRun.value?.id === runId && prdViewMode.value === 'markdown') fullPrdMarkdown.value = String(res?.content || '')
  } catch {
    if (activeRun.value?.id === runId) fullPrdMarkdown.value = ''
  }
}

function openPrdForRun(row: any) {
  if (!row?.id) return
  emit('preview-prd', {
    runId: row.id,
    title: `PRD 预览 · 挖掘任务 #${row.id}`,
    subtitle: `${row.stats?.modules_count || 0} 个业务模块 · ${row.stats?.draft_requirements_count || 0} 条需求 · ${row.stats?.prd_chars || 0} 字`,
  })
}

function openPrdForDoc(row: any) {
  if (!row?.id) return
  emit('preview-prd', {
    documentId: row.id,
    title: row.title || `PRD 文档 #${row.id}`,
    subtitle: `版本 ${row.version_label || 'v1'} · ${row.length || 0} 字`,
  })
}

async function selectRun(row: any) {
  try {
    stopPolling()
    prdViewMode.value = 'reqs'
    fullPrdMarkdown.value = ''
    activeRun.value = await api.miningRunDetail(row.id)
    resetSelection()
    if (activeRun.value.status === 'running' || activeRun.value.status === 'pending') {
      startPolling()
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '读取任务详情失败')
  }
}

function startPolling() {
  stopPolling()
  pollTimer = window.setInterval(() => {
    refreshRuns().catch(() => undefined)
  }, 2000)
}

async function saveSource() {
  savingSrc.value = true
  try {
    await api.createRepoSource(props.projectId, { ...srcForm })
    ElMessage.success('仓库源已保存')
    addOpen.value = false
    await loadAll()
  } catch (e: any) {
    ElMessage.error(e?.message || '保存失败')
  } finally {
    savingSrc.value = false
  }
}

async function testSource(row: any) {
  testingId.value = row.id
  try {
    const res: any = await api.testRepoSource(props.projectId, row.id)
    ElMessage.success(`连接正常${res.commit_sha ? `（HEAD ${res.commit_sha}）` : ''}`)
    await loadAll()
  } catch (e: any) {
    ElMessage.error(e?.message || '连接失败')
  } finally {
    testingId.value = null
  }
}

async function removeSource(row: any) {
  try {
    await api.deleteRepoSource(props.projectId, row.id)
    ElMessage.success('已删除仓库源')
    await loadAll()
  } catch (e: any) {
    ElMessage.error(e?.message || '删除失败')
  }
}

async function startRun() {
  starting.value = true
  try {
    const created: any = await api.startRequirementMining(props.projectId, { ...runForm })
    runForm.login_password = ''
    runForm.use_semantic_llm = false
    resetSelection()
    prdViewMode.value = 'reqs'
    fullPrdMarkdown.value = ''
    activeRun.value = await api.miningRunDetail(created.id)
    subTab.value = 'runs'
    await refreshRuns()
    startPolling()
  } catch (e: any) {
    ElMessage.error(e?.message || '启动失败')
  } finally {
    starting.value = false
  }
}

async function cancelRun() {
  if (!activeRun.value) return
  try {
    await api.cancelMiningRun(activeRun.value.id)
    ElMessage.info('已发出取消请求')
  } catch (e: any) {
    ElMessage.error(e?.message || '取消失败')
  }
}

function onSelectionChange(rows: any[]) {
  selectedKeys.value = rows.filter(canSelectDraft).map((r) => r.origin_key).filter(Boolean)
}

async function applyRun() {
  if (!activeRun.value || !selectedKeys.value.length) return
  applying.value = true
  try {
    const res: any = await api.applyMiningRun(activeRun.value.id, {
      selected_origin_keys: selectedKeys.value,
      only_confirmed: applyOnlyConfirmed.value,
    })
    ElMessage.success(
      `入库完成：新增 ${res.created_count}、更新 ${res.updated_count}、正文未变 ${res.skipped_unchanged_count}、新增证据 ${res.evidence_added || 0}、保护已有版本 ${res.skipped_manual_count}` +
      (res.skipped_archived_count ? `、保留归档 ${res.skipped_archived_count}` : ''),
    )
    resetSelection()
    await refreshRuns()
    emit('applied')
  } catch (e: any) {
    ElMessage.error(e?.message || '入库失败')
  } finally {
    applying.value = false
  }
}

watch(prdViewMode, (mode) => {
  if (mode === 'markdown' && activeRun.value?.status === 'done' && !fullPrdMarkdown.value) {
    void loadFullPrd(activeRun.value.id)
  }
})
watch(visible, (open) => {
  if (open) loadAll()
  else stopPolling()
})
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.m-section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
.m-sub { display: block; font-size: 12px; color: var(--ink-3); margin-top: 2px; }
.m-dim { color: var(--ink-3); font-size: 12px; }
.m-inline { display: flex; align-items: center; gap: 8px; }
.m-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.m-checks { display: flex; flex-wrap: wrap; gap: 16px; margin-top: 4px; }
.m-launch-bar { display: flex; align-items: center; gap: 14px; margin-top: 14px; }
.m-active-card { padding: 12px 14px; border-radius: 10px; background: var(--surface-2); margin-bottom: 12px; }
.m-active-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; gap: 10px; }
.m-kpi-strip { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 8px; margin: 10px 0; }
.m-kpi { padding: 8px 10px; border-radius: 8px; background: var(--surface); border: 1px solid var(--line-soft); }
.m-kpi span { display: block; font-size: 11px; color: var(--ink-3); }
.m-kpi b { font-size: 18px; color: var(--ink); }
.m-kpi.ok b { color: var(--ok, #16a34a); }
.m-kpi.warn b { color: #d97706; }
.m-kpi.danger b { color: var(--danger, #dc2626); }
.m-filter-row { margin: 8px 0; }
.m-prd-toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 10px; flex-wrap: wrap; }
.m-prd-reader-box { height: 440px; overflow: hidden; padding: 8px; border-radius: 10px; background: var(--surface, #0e1715); border: 1px solid var(--line-soft); }
.m-prd-reader-box :deep(.prd-toc),
.m-prd-reader-box :deep(.prd-body-wrap) { max-height: 420px; }
.m-runs-table { cursor: pointer; }
</style>
