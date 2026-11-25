<template>
  <div>
    <PageHeader :title="t('eff.title')" :crumb="t('eff.crumb')" :back="`/report/${pid}`">
      <el-button :loading="busy" @click="load"><el-icon><Refresh /></el-icon>{{ t('eff.reassess') }}</el-button>
    </PageHeader>

    <div v-if="d" class="panel">
      <div class="sum">
        <div class="sc"><b>{{ d.summary.total }}</b><span>{{ t('eff.sumTotal') }}</span></div>
        <div class="sc"><b>{{ d.summary.link_rate }}%</b><span>{{ t('eff.sumLink') }}</span></div>
        <div class="sc"><b>{{ d.summary.assertion_rate }}%</b><span>{{ t('eff.sumAssertion') }}</span></div>
        <div class="sc"><b class="hi">{{ d.summary.proxy_recall }}%</b><span>{{ t('eff.sumProxy') }}</span></div>
        <div class="sc" v-if="d.real_recall">
          <b class="hi">{{ d.real_recall.recall_rate }}%</b>
          <span>真实复现召回率 ({{ d.real_recall.reproduced_defects }}/{{ d.real_recall.total_defects }})</span>
        </div>
        <div class="sc"><b>{{ d.gap_total }}</b><span>{{ t('eff.sumGap') }}</span></div>
      </div>

      <div class="hintbox def">
        <div class="sb-h">{{ t('eff.definitionHead') }}</div>
        <p>{{ d.definition }}</p>
      </div>

      <div class="sb-h" style="margin-top:18px">{{ t('eff.groupHead') }}</div>
      <el-table :data="d.groups" size="small">
        <el-table-column prop="group" :label="t('eff.colGroup')" min-width="120" />
        <el-table-column prop="total" :label="t('eff.colDefects')" width="80" />
        <el-table-column prop="with_case" :label="t('eff.colWithCase')" width="90" />
        <el-table-column prop="assertion_backed" :label="t('eff.colAssertion')" width="90" />
        <el-table-column prop="executed" :label="t('eff.colExecuted')" width="90" />
        <el-table-column :label="t('eff.colProxyRecall')" width="105">
          <template #default="s">{{ s.row.proxy_recall }}%</template>
        </el-table-column>
      </el-table>

      <div class="sb-h" style="margin-top:18px">{{ t('eff.gapHead') }}</div>
      <!-- 下钻：缺口行带缺陷 id 时直接跳缺陷详情；旧接口无 id 时退回报告页锚点。另提供「复制编号」。 -->
      <p class="dim drillhint">{{ t('eff.drillHint') }}</p>
      <el-table :data="d.gaps" size="small" height="320">
        <el-table-column :label="t('eff.colCode')" width="150">
          <template #default="s">
            <EntityRef
              type="defect"
              :id="s.row.id"
              :code="s.row.code"
              :title="s.row.title"
              compact
            />
          </template>
        </el-table-column>
        <el-table-column prop="severity" :label="t('eff.colSeverity')" width="90" />
        <el-table-column prop="group" :label="t('eff.colGroup')" width="110" />
        <el-table-column prop="title" :label="t('eff.colDefects')" min-width="260" show-overflow-tooltip />
        <el-table-column :label="t('eff.colStatus')" width="140">
          <template #default="s">
            <el-tag v-if="!s.row.with_case" size="small" type="danger" effect="light">{{ t('eff.noCase') }}</el-tag>
            <el-tag v-else size="small" type="warning" effect="light">{{ t('eff.missingAssertion') }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="132" fixed="right">
          <template #default="s">
            <el-button size="small" text class="copybtn" @click="copyCode(s.row.code)">
              <el-icon><CopyDocument /></el-icon>{{ t('eff.copyCode') }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <p class="dim" style="margin-top:10px;font-size:11.5px">
        {{ t('eff.gapFoot', { pid }) }}
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import EntityRef from '../components/EntityRef.vue'
import { Refresh, CopyDocument } from '@element-plus/icons-vue'

const route = useRoute()
const router = useRouter()
const pid = computed(() => Number(route.params.projectId))
const d = ref<any>(null)
const busy = ref(false)
async function load() {
  busy.value = true
  try { d.value = await api.effectiveness(pid.value) } finally { busy.value = false }
}

/** 复制缺陷编号：http(s)/localhost 下用 Clipboard API，失败退回 execCommand 兜底 */
async function copyCode(code: string) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(code)
    } else {
      legacyCopy(code)
    }
    ElMessage.success(t('eff.copied', { code }))
  } catch {
    try {
      legacyCopy(code)
      ElMessage.success(t('eff.copied', { code }))
    } catch {
      ElMessage.error(t('eff.copyFailed'))
    }
  }
}
function legacyCopy(text: string) {
  const ta = document.createElement('textarea')
  ta.value = text
  ta.setAttribute('readonly', '')
  ta.style.position = 'fixed'
  ta.style.top = '-1000px'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  const ok = document.execCommand('copy')
  document.body.removeChild(ta)
  if (!ok) throw new Error('execCommand copy failed')
}

/** 下钻：跳到报告页缺陷分布锚点（报告页 onMounted 里识别 #defects 并滚动到位） */
function openDefects() {
  router.push({ path: `/report/${pid.value}`, hash: '#defects' })
}

onMounted(load)
</script>

<style scoped>
.sum { display: flex; gap: 30px; align-items: flex-end; padding-bottom: 14px; border-bottom: 1px solid var(--line-soft); flex-wrap: wrap; }
.sc { display: flex; flex-direction: column; gap: 2px; }
.sc b { font-size: 26px; letter-spacing: -.02em; }
.sc b.hi { color: var(--brand-ink); }
.sc span { font-size: 11.5px; color: var(--ink-3); }
.def { margin-top: 14px; }
.def p { margin: 4px 0 0; font-size: 12.5px; color: var(--ink-2); line-height: 1.7; }
.drillhint { margin: 0 0 8px; font-size: 11.5px; line-height: 1.6; }
.codelink {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px; font-weight: 600; color: var(--brand-ink); text-decoration: none;
  border-bottom: 1px dashed rgba(91, 91, 246, .45); cursor: pointer;
}
.codelink:hover { color: var(--brand); border-bottom-color: var(--brand); }
.copybtn { font-size: 12px; }
</style>
