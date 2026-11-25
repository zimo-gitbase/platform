<template>
  <div>
    <PageHeader :crumb="t('elements.crumb')" :title="t('elements.title')"
      :sub="t('elements.sub')">
      <el-button @click="openDesktopDlg">桌面控件采集 (macOS/Win)</el-button>
      <el-button type="primary" plain :disabled="!pages.length && !desktopPages.length" @click="openPoExport(currentPage?.id)">
        导出 Page Object 代码
      </el-button>
      <el-button @click="copyToken"><el-icon><Key /></el-icon>{{ t('elements.copyToken') }}</el-button>
      <el-button type="danger" plain :disabled="!pages.length" @click="removeAll">
        <el-icon><Delete /></el-icon>{{ t('elements.removeAll') }}
      </el-button>
    </PageHeader>

    <!-- ============ 自动抓取 ============ -->
    <div class="panel crawler">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">{{ t('elements.crawlTitle') }}</span>
          <span class="section-sub">{{ t('elements.crawlSub') }}</span>
        </div>
        <el-tag v-if="jobVisible" size="small" :type="statusTagType">{{ statusLabel }}</el-tag>
      </div>
      <div class="crawlform">
        <div class="cf">
          <label>{{ t('elements.entryUrl') }}</label>
          <el-input v-model="crawl.url" placeholder="http://127.0.0.1:9000" />
        </div>
        <div class="cf">
          <label>{{ t('elements.loginUser') }}</label>
          <el-input v-model="crawl.username" :placeholder="t('elements.optionalPh')" />
        </div>
        <div class="cf">
          <label>{{ t('elements.loginPwd') }}</label>
          <el-input v-model="crawlPwd" type="password" show-password :placeholder="t('elements.optionalPh')" />
        </div>
        <div class="cf narrow">
          <label>{{ t('elements.maxPages') }}</label>
          <el-input-number v-model="crawl.maxPages" :min="1" :max="100" controls-position="right" />
        </div>
        <div class="cf narrow">
          <label>{{ t('elements.timeoutSec') }}</label>
          <el-input-number v-model="crawl.timeoutSeconds" :min="30" :max="1800" :step="30" controls-position="right" />
        </div>
        <el-button type="primary" @click="startCrawl" :loading="starting" :disabled="jobStatus === 'running'">
          <el-icon><VideoPlay /></el-icon>{{ t('elements.startCrawl') }}
        </el-button>
      </div>
      <p class="panel-note" style="margin-top:10px">
        {{ t('elements.crawlNote') }}
      </p>
      <div v-if="startErr" class="callout danger" style="margin-top:10px">{{ startErr }}</div>

      <div v-if="jobVisible" class="jobpanel">
        <div class="jstats">
          <div class="jstat"><b>{{ pagesDone }}</b><span>{{ t('elements.pagesDone', { max: crawl.maxPages }) }}</span></div>
          <div class="jstat"><b>{{ elementsDone }}</b><span>{{ t('elements.elementsDone') }}</span></div>
          <div class="jstat"><b>{{ elapsed }}</b><span>{{ t('elements.seconds') }}<template v-if="jobStatus === 'running'"> {{ t('elements.limitSec', { n: crawl.timeoutSeconds }) }}</template></span></div>
          <el-button v-if="jobStatus === 'running'" size="small" type="danger" plain @click="stopCrawl">{{ t('elements.stopCrawl') }}</el-button>
        </div>
        <div v-if="jobStatus === 'running'" class="jcurrent">
          <span class="spin"></span>{{ t('elements.currentView') }}<b>{{ currentView || currentUrl || t('elements.openingBrowser') }}</b>
          <span v-if="currentView && currentUrl" class="dim">（{{ currentUrl }}）</span>
        </div>
        <div v-if="jobMessage" :class="['callout', jobStatus === 'error' ? 'danger' : 'plain']" style="margin-top:8px">{{ jobMessage }}</div>
        <div ref="logBox" class="crawl-log">
          <div v-for="(line, i) in logLines" :key="i" :class="line.kind">{{ line.text }}</div>
        </div>
      </div>
    </div>

    <!-- ============ 元素库 ============ -->
    <div class="panel library">
      <div class="lib-layout">
        <aside class="lib-nav">
          <div class="navhead">
            <span>{{ t('elements.navHead') }}</span>
            <span class="dim">{{ t('elements.viewCount', { n: pages.length }) }}</span>
          </div>
          <el-tree v-if="pages.length" ref="treeRef" :data="treeData" node-key="key"
                   :props="{ label: 'label', children: 'children' }" default-expand-all
                   highlight-current @node-click="onTreeClick">
            <template #default="{ data }">
              <span class="tree-label">{{ data.label }}</span>
              <el-tag v-if="data.count" size="small" type="info" class="tree-count">{{ data.count }}</el-tag>
            </template>
          </el-tree>
          <div v-else class="empty" style="padding:26px 12px">
            <div class="art"><el-icon :size="20"><Grid /></el-icon></div>
            <div class="t">{{ t('elements.noPages') }}</div>
            <div class="d">{{ t('elements.noPagesHint') }}</div>
          </div>
        </aside>

        <section class="lib-detail">
          <!-- 全局框架 -->
          <template v-if="sharedSel">
            <div class="detail-head">
              <div>
                <div class="dcrumb">{{ t('elements.sharedTitle') }}</div>
                <div class="durl">{{ sharedSel.base }} · {{ t('elements.sharedMeta', { n: sharedSel.count }) }}</div>
              </div>
            </div>
            <div class="genbar">
              <div class="gfield"><label>{{ t('elements.pageClass') }}</label><el-input v-model="pageName" :placeholder="t('elements.pageClassPh')" /></div>
              <div class="gfield"><label>{{ t('elements.caseTitle') }}</label><el-input v-model="title" :placeholder="t('elements.caseTitlePh')" /></div>
              <el-button type="primary" :disabled="!selected.length" @click="generate">
                <el-icon><MagicStick /></el-icon>{{ t('elements.genCaseShared') }}
              </el-button>
            </div>
            <div v-if="msg" :class="['callout', isErr ? 'danger' : 'plain']" style="margin:10px 0">{{ msg }}</div>
            <div v-for="g in regionGroups" :key="g.region" class="region-block">
              <div class="region-title">{{ g.region }}<span class="dim">{{ t('elements.elemCountDot', { n: g.elements.length }) }}</span></div>
              <el-table :data="g.elements" size="small" :row-class-name="rowClass" @row-click="onRowClick" @selection-change="(s: any[]) => onGroupSelect(g.region, s)">
                <el-table-column type="selection" width="44" />
                <el-table-column label="#" width="52"><template #default="s"><span class="num-badge">{{ numOf(s.row.id) }}</span></template></el-table-column>
                <el-table-column :label="t('elements.colDesc')" min-width="180"><template #default="s">{{ describe(s.row) }}</template></el-table-column>
                <el-table-column :label="t('elements.colName')" min-width="130"><template #default="s">{{ s.row.name }}</template></el-table-column>
                <el-table-column :label="t('elements.colBest')" min-width="220"><template #default="s"><span class="mono">{{ best(s.row) }}</span></template></el-table-column>
                <el-table-column :label="t('elements.colStatus')" width="92"><template #default="s"><el-tag size="small" :type="s.row.status === 'valid' ? 'success' : 'info'">{{ s.row.status === 'valid' ? t('elements.tagValid') : t('elements.tagInvalid') }}</el-tag></template></el-table-column>
              </el-table>
            </div>
          </template>

          <!-- 具体页面 -->
          <template v-else-if="currentPage">
            <div class="detail-head">
              <div>
                <div class="dcrumb">{{ currentPage.name || currentPage.title || t('elements.untitled') }}</div>
                <div class="durl">{{ currentPage.url }} · {{ t('elements.ownCount', { n: ownCount }) }}<span v-if="sharedCount">{{ t('elements.sharedExtra', { n: sharedCount }) }}</span><span v-if="currentPage.updated_at">{{ t('elements.updatedAt', { at: currentPage.updated_at.slice(0, 19).replace('T', ' ') }) }}</span></div>
              </div>
              <el-button size="small" type="danger" plain @click="removePage"><el-icon><Delete /></el-icon>{{ t('elements.removePage') }}</el-button>
            </div>

            <div v-if="stateGroup.length > 1" class="stateblock">
              <div class="state-tabs">
                <span class="st-label">{{ t('elements.samePageStates') }}</span>
                <button v-for="st in stateGroup" :key="st.id" class="st-btn"
                        :class="{ on: st.id === currentPageId }" @click="selectPage(st.id)">
                  {{ st.id === stateGroup[0].id ? t('elements.thisPage') : stateLabel(st) }}
                </button>
              </div>
              <p class="state-note">{{ t('elements.stateNote') }}</p>
            </div>

            <div v-if="currentPage.has_shot" class="shot-panel">
              <div class="shot-wrap">
                <img v-if="shotUrl" :src="shotUrl" class="shot-img" :alt="t('elements.shotAlt')" />
                <div v-for="m in markers" :key="m.id" class="marker" :class="{ active: m.id === activeId }"
                     :style="{ left: m.left + '%', top: m.top + '%' }" @click="activate(m.id, true)">{{ m.num }}</div>
              </div>
              <div class="shot-note">
                {{ t('elements.shotNote') }}
                <span v-if="coveredCount">{{ t('elements.coveredNote', { n: coveredCount }) }}</span>
              </div>
            </div>

            <div class="genbar">
              <div class="gfield"><label>{{ t('elements.pageClass') }}</label><el-input v-model="pageName" :placeholder="t('elements.pageClassPhLogin')" /></div>
              <div class="gfield"><label>{{ t('elements.caseTitle') }}</label><el-input v-model="title" :placeholder="t('elements.caseTitlePh')" /></div>
              <div class="gfield narrow"><label>{{ t('elements.engine') }}</label>
                <el-select v-model="genLanguage">
                  <el-option :label="t('elements.engineTs')" value="ts" />
                  <el-option :label="t('elements.enginePy')" value="py" />
                </el-select>
              </div>
              <div class="gswitch"><span>{{ t('elements.showShared') }}</span><el-switch v-model="includeShared" /></div>
              <el-button type="primary" :disabled="!selected.length" @click="generate">
                <el-icon><MagicStick /></el-icon>{{ t('elements.genSelected') }}
              </el-button>
              <el-button @click="generateWholePage">{{ t('elements.genWholePage') }}</el-button>
            </div>
            <div v-if="msg" :class="['callout', isErr ? 'danger' : 'plain']" style="margin:10px 0">{{ msg }}</div>

            <div v-for="g in regionGroups" :key="g.region" class="region-block">
              <div class="region-title">{{ g.region }}<span class="dim">{{ t('elements.elemCountDot', { n: g.elements.length }) }}</span></div>
              <el-table :data="g.elements" size="small" :row-class-name="rowClass" @row-click="onRowClick" @selection-change="(s: any[]) => onGroupSelect(g.region, s)">
                <el-table-column type="selection" width="44" />
                <el-table-column label="#" width="52"><template #default="s"><span class="num-badge">{{ numOf(s.row.id) }}</span></template></el-table-column>
                <el-table-column :label="t('elements.colDesc')" min-width="180">
                  <template #default="s">
                    <span :id="'elrow-' + s.row.id">{{ describe(s.row) }}</span>
                    <el-tag v-if="s.row.covered" size="small" type="info" style="margin-left:6px">{{ t('elements.tagCovered') }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column :label="t('elements.colName')" min-width="130"><template #default="s">{{ s.row.name }}</template></el-table-column>
                <el-table-column :label="t('elements.colBest')" min-width="220"><template #default="s"><span class="mono">{{ best(s.row) }}</span></template></el-table-column>
                <el-table-column :label="t('elements.colStatus')" width="92"><template #default="s"><el-tag size="small" :type="s.row.status === 'valid' ? 'success' : 'info'">{{ s.row.status === 'valid' ? t('elements.tagValid') : t('elements.tagInvalid') }}</el-tag></template></el-table-column>
              </el-table>
            </div>
            <div v-if="!detailRows.length" class="empty">
              <div class="art"><el-icon :size="20"><Grid /></el-icon></div>
              <div class="t">{{ t('elements.emptyTitle') }}</div>
              <div class="d">{{ t('elements.emptyHint') }}</div>
            </div>
          </template>

          <div v-else class="empty">
            <div class="art"><el-icon :size="22"><Grid /></el-icon></div>
            <div class="t">{{ t('elements.pickView') }}</div>
            <div class="d">{{ t('elements.pickViewHint') }}</div>
          </div>
        </section>
      </div>
    </div>

    <!-- 桌面端元素库展示区 -->
    <div v-if="desktopPages.length" class="panel" style="margin-top:18px">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">桌面端元素库 (macOS / Windows Page Objects)</span>
          <span class="section-sub">共 {{ desktopPages.length }} 个桌面窗口视图</span>
        </div>
      </div>
      <el-table :data="desktopPages" size="small">
        <el-table-column prop="name" label="窗口/视图名" min-width="180" />
        <el-table-column prop="platform" label="平台" width="100" />
        <el-table-column prop="count" label="控件数" width="90" />
        <el-table-column prop="url" label="URI" min-width="240" />
        <el-table-column label="操作" width="180" align="right">
          <template #default="s">
            <el-button size="small" type="primary" plain @click="openPoExport(s.row.id)">导出 PO 代码</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- Page Object 代码导出预览弹窗 -->
    <el-dialog v-model="poDlg" title="Page Object 免手写选择器代码导出" width="680px">
      <div class="row" style="margin-bottom:12px;justify-content:space-between">
        <el-radio-group v-model="poLang" size="small" @change="fetchPoCode">
          <el-radio-button value="python">Python Page Object</el-radio-button>
          <el-radio-button value="ts">TypeScript Page Object</el-radio-button>
        </el-radio-group>
        <el-button size="small" type="primary" @click="copyPoCode">复制代码</el-button>
      </div>
      <pre class="out" style="max-height:380px;overflow:auto">{{ poCode || '正在生成 Page Object 代码…' }}</pre>
    </el-dialog>

    <!-- 桌面端控件采集弹窗 -->
    <el-dialog v-model="desktopDlg" title="桌面应用控件树采集 (macOS / Windows)" width="600px">
      <el-form label-position="top">
        <div class="row" style="gap:12px">
          <el-form-item label="桌面平台" style="width:150px">
            <el-select v-model="deskForm.platform">
              <el-option label="macOS (AXUI)" value="macos" />
              <el-option label="Windows (UIA)" value="windows" />
            </el-select>
          </el-form-item>
          <el-form-item label="应用名称" style="flex:1">
            <el-input v-model="deskForm.app_name" placeholder="如：BiliMusicDesktop" />
          </el-form-item>
          <el-form-item label="窗口名称" style="flex:1">
            <el-input v-model="deskForm.page_name" placeholder="如：PlayerWindow" />
          </el-form-item>
        </div>
        <el-form-item label="控件树 JSON 数组 ([{name, role, identifier, title}])">
          <el-input v-model="deskForm.controlsJson" type="textarea" :rows="6" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="desktopDlg = false">取消</el-button>
        <el-button type="primary" :loading="deskBusy" @click="submitDesktopElements">采集入库</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox, ElMessage } from 'element-plus'
import { api, getToken, fetchPageShot } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'
import { Key, Delete, VideoPlay, MagicStick, Grid } from '@element-plus/icons-vue'
const route = useRoute(); const router = useRouter()
const pid = Number(route.params.projectId)
const pages = ref<any[]>([]); const sharedGroupsData = ref<any[]>([])
const currentPageId = ref(0); const sharedBase = ref('')
const includeShared = ref(false); const activeId = ref(0)
const groupSel = ref<Record<string, number[]>>({})
const pageName = ref(''); const title = ref(''); const msg = ref(''); const isErr = ref(false)
const genLanguage = ref('ts')
const treeRef = ref<any>(null); const shotUrl = ref('')
const currentPage = computed(() => pages.value.find(p => p.id === currentPageId.value) || null)
const sharedSel = computed(() => sharedGroupsData.value.find(g => g.base === sharedBase.value) || null)
const selected = computed(() => Object.values(groupSel.value).flat())
const totalElementCount = computed(() =>
  pages.value.reduce((sum, p) => sum + (p.count || 0), 0))
async function removeAll() {
  if (!pages.value.length) return
  try {
    await ElMessageBox.confirm(
      `确定删除这个网站的全部元素内容吗？将删除 ${pages.value.length} 个视图、共 ${totalElementCount.value} 个元素（连同页面截图），删除后不可恢复，需要时重新抓取即可。`,
      '删除全部元素', { type: 'warning', confirmButtonText: '全部删除', cancelButtonText: '取消' })
  } catch { return }
  try {
    const r = await api.deleteAllElements(pid)
    currentPageId.value = 0; sharedBase.value = ''
    await load()
    ElMessage.success(`已删除全部 ${r.deleted_pages} 个视图、${r.deleted_elements} 个元素`)
  } catch (e: any) { ElMessage.error(e.message) }
}
function describe(row: any) { return row.semantic || row.name }
function best(row: any) {
  const locs = row.locators || []
  if (!locs.length) return '—'
  const b = [...locs].sort((a, b) => (b.score || 0) - (a.score || 0))[0]
  return `${b.strategy}: ${b.value}`
}
// ---- 当前详情要展示的元素行（视图内容 / 全局框架） ----
const detailRows = computed(() => {
  if (sharedSel.value) return sharedSel.value.elements
  if (!currentPage.value) return []
  return currentPage.value.elements.filter((e: any) => includeShared.value || !e.shared)
})
const ownCount = computed(() => currentPage.value ? currentPage.value.elements.filter((e: any) => !e.shared).length : 0)
const sharedCount = computed(() => currentPage.value ? currentPage.value.elements.filter((e: any) => e.shared).length : 0)
const REGION_ORDER = ['导航', '页头', '主体', '弹窗', '页脚']
const regionGroups = computed(() => {
  const groups: Record<string, any[]> = {}
  for (const el of detailRows.value) {
    const r = REGION_ORDER.includes(el.region) ? el.region : '主体'
    ;(groups[r] ||= []).push(el)
  }
  return REGION_ORDER.filter(r => groups[r]?.length).map(r => ({ region: r, elements: groups[r] }))
})
const numMap = computed(() => {
  const map: Record<number, number> = {}
  let n = 0
  regionGroups.value.forEach(g => g.elements.forEach((el: any) => { if (!el.covered) map[el.id] = ++n }))
  return map
})
function numOf(id: number) { return numMap.value[id] || '' }
const markers = computed(() => {
  const vp = (currentPage.value && currentPage.value.shot_vp && currentPage.value.shot_vp.length === 2)
    ? currentPage.value.shot_vp : [1280, 800]
  return detailRows.value.filter((e: any) => e.box && e.box.w && !e.covered)
    .map((e: any) => ({ id: e.id, num: numMap.value[e.id],
      left: (e.box.x + e.box.w / 2) / vp[0] * 100, top: (e.box.y + e.box.h / 2) / vp[1] * 100 }))
    .filter((m: any) => m.num)
})
const coveredCount = computed(() => currentPage.value
  ? currentPage.value.elements.filter((e: any) => e.covered).length : 0)
// ---- 同页状态切换：网址完全相同的视图才是同一个页面的不同状态（本页 + 各弹窗/子状态）。
// 不能按 base 分组：哈希路由的站点所有页面同 base，按 base 分组会把主导航各页全算进来。 ----
const stateGroup = computed(() => {
  const cur = currentPage.value
  if (!cur) return [] as any[]
  const family = pages.value.filter(p => p.url === cur.url)
  if (family.length < 2) return [] as any[]
  return [...family].sort((a, b) =>
    (a.click_path || []).length - (b.click_path || []).length || a.id - b.id)
})
function stateLabel(p: any) {
  const seg = (p.name || p.title || '状态').split(' › ').pop() || '状态'
  return p.elements.some((e: any) => e.region === '弹窗') ? `弹窗 · ${seg}` : seg
}
function rowClass({ row }: any) {
  return [row.id === activeId.value ? 'row-active' : '', row.covered ? 'row-covered' : ''].join(' ')
}
function activate(id: number, scroll = false) {
  activeId.value = id
  if (scroll) nextTick(() => {
    const el = document.getElementById('elrow-' + id)
    if (el) el.scrollIntoView({ block: 'center', behavior: 'smooth' })
  })
}
function onRowClick(row: any) { activate(row.id) }
function onGroupSelect(region: string, rows: any[]) { groupSel.value[region] = rows.map(r => r.id) }
function selectPage(id: number) {
  currentPageId.value = id; sharedBase.value = ''; groupSel.value = {}; activeId.value = 0
  nextTick(() => { const k = pageKeyMap.value[id]; if (k && treeRef.value) treeRef.value.setCurrentKey(k) })
}
function selectShared(base: string) {
  sharedBase.value = base; groupSel.value = {}; activeId.value = 0
  nextTick(() => { if (treeRef.value) treeRef.value.setCurrentKey('shared|' + base) })
}
function onTreeClick(data: any) {
  if (data.sharedBase) selectShared(data.sharedBase)
  else if (data.pageId) selectPage(data.pageId)
}
watch(currentPageId, async () => {
  if (shotUrl.value) { URL.revokeObjectURL(shotUrl.value); shotUrl.value = '' }
  const p = currentPage.value
  if (p && p.has_shot) {
    try { shotUrl.value = await fetchPageShot(pid, p.id) } catch { /* 无截图时不显示面板 */ }
  }
})
// ---- 按网站结构建导航树：全局框架节点 + 剥公共前缀后的视图层级 ----
const pageKeyMap = ref<Record<number, string>>({})
const treeData = computed(() => {
  const segOf = (p: any) => (p.name || '').split(' › ').map((s: string) => s.trim()).filter(Boolean)
  const named = pages.value.filter(p => segOf(p).length)
  let prefix: string[] = []
  if (named.length && named.length === pages.value.length) {
    prefix = segOf(named[0])
    for (const p of named.slice(1)) {
      const s = segOf(p); let i = 0
      while (i < prefix.length && i < s.length && prefix[i] === s[i]) i++
      prefix = prefix.slice(0, i)
    }
  }
  const root: any = { key: 'root', label: prefix.join(' › ') || '全部页面', children: [] }
  for (const g of sharedGroupsData.value) {
    root.children.push({ key: 'shared|' + g.base, label: '全局框架', sharedBase: g.base, count: g.count, children: [] })
  }
  const keyMap: Record<number, string> = {}
  const urlTail = (p: any) => {
    try {
      const u = new URL(p.url)
      return (u.hash ? u.hash.slice(1) : '') || u.pathname.split('/').filter(Boolean).pop() || ('视图 ' + p.id)
    } catch { return '视图 ' + p.id }
  }
  const insert = (node: any, segs: string[], p: any, pathKey: string) => {
    if (!segs.length) {
      if (node.pageId) {
        const child = { key: pathKey + '|dup' + p.id, label: urlTail(p), pageId: p.id, count: p.count, children: [] }
        node.children.push(child); keyMap[p.id] = child.key; return
      }
      node.pageId = p.id; node.count = p.count; keyMap[p.id] = node.key; return
    }
    let child = node.children.find((c: any) => c.label === segs[0] && c.children && !c.sharedBase)
    if (!child) { child = { key: pathKey + '/' + segs[0], label: segs[0], children: [] }; node.children.push(child) }
    insert(child, segs.slice(1), p, child.key)
  }
  let homeUsed = false
  for (const p of pages.value) {
    let segs = segOf(p).slice(prefix.length)
    if (!segs.length) {
      segs = [homeUsed ? '首页 · ' + urlTail(p) : '首页']
      homeUsed = true
    }
    insert(root, segs, p, 'root')
  }
  pageKeyMap.value = keyMap
  return [root]
})
// ---- 自动抓取：任务化 + 流式进度（快照轮询为真相源，流只做加速，状态必然终止） ----
const crawl = ref<any>({ url: '', username: '', maxPages: 30, timeoutSeconds: 300 })
const crawlPwd = ref(''); const starting = ref(false); const startErr = ref('')
const jobId = ref(0); const jobVisible = ref(false); const jobStatus = ref('')
const jobMessage = ref(''); const currentUrl = ref(''); const currentView = ref('')
const pagesDone = ref(0); const elementsDone = ref(0)
const logLines = ref<{ text: string, kind: string }[]>([])
const logBox = ref<any>(null); const elapsed = ref(0)
let timer: any = null; let startedAt = 0; let pollTimer: any = null
let seenEvents = 0; let lastPagesDone = -1; let finalized = false; let streamAbort: any = null
const STATUS_LABEL: Record<string, string> = { running: '抓取中', done: '已完成', error: '抓取失败', timeout: '已超时', cancelled: '已停止' }
const statusLabel = computed(() => STATUS_LABEL[jobStatus.value] || jobStatus.value)
const statusTagType = computed(() => jobStatus.value === 'done' ? 'success' : jobStatus.value === 'running' ? 'warning' : jobStatus.value === 'error' ? 'danger' : 'info')
function pushLog(text: string, kind = '') {
  logLines.value.push({ text, kind })
  nextTick(() => { if (logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight })
}
function startTimer() {
  startedAt = Date.now(); elapsed.value = 0
  stopTimer()
  timer = setInterval(() => { elapsed.value = Math.floor((Date.now() - startedAt) / 1000) }, 500)
}
function stopTimer() { if (timer) { clearInterval(timer); timer = null } }
function stopWatching() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
  if (streamAbort) { try { streamAbort.abort() } catch { /* 已关闭 */ } streamAbort = null }
}
async function finalize(status: string, message: string) {
  if (finalized) return
  finalized = true
  jobStatus.value = status; jobMessage.value = message || jobMessage.value
  stopTimer(); stopWatching()
  await load()
}
function handleEvent(ev: any) {
  if (!ev || !ev.type) return
  if (ev.type === 'stage') pushLog(ev.text, 'dim')
  else if (ev.type === 'visiting') { currentUrl.value = ev.url; currentView.value = ev.view || '' }
  else if (ev.type === 'page') {
    pagesDone.value = ev.pages_done; elementsDone.value = ev.elements_done
    currentUrl.value = ev.url; currentView.value = ev.view || ''
    pushLog(`✓ ${ev.view || ev.url} — 本页 ${ev.count} 个元素`, 'ok')
  }
}
let polling = false
async function pollOnce(jid: number) {
  if (polling || finalized) return
  polling = true
  try {
    const snap = await api.crawlJob(pid, jid)
    const events = snap.events || []
    while (seenEvents < events.length) { handleEvent(events[seenEvents]); seenEvents++ }
    pagesDone.value = snap.pages_done; elementsDone.value = snap.elements_done
    if (snap.current_url) currentUrl.value = snap.current_url
    if (snap.pages_done !== lastPagesDone) {
      lastPagesDone = snap.pages_done
      if (snap.pages_done > 0) load()
    }
    if (snap.status !== 'running') await finalize(snap.status, snap.message)
  } catch { /* 后端短暂无响应时下轮再试 */ }
  polling = false
}
async function watchStream(jid: number) {
  streamAbort = new AbortController()
  const resp = await fetch(`/api/projects/${pid}/elements/crawl/${jid}/stream`, {
    headers: { Authorization: `Bearer ${getToken()}` }, signal: streamAbort.signal })
  if (!resp.ok || !resp.body) return
  const reader = resp.body.getReader()
  while (!finalized) {
    const { done } = await reader.read()
    if (done) break
    pollOnce(jid)
  }
}
async function startCrawl() {
  startErr.value = ''
  if (!crawl.value.url) { startErr.value = '请先填入口地址'; return }
  starting.value = true
  try {
    const payload: any = { start_url: crawl.value.url, max_pages: crawl.value.maxPages,
      timeout_seconds: crawl.value.timeoutSeconds, username: crawl.value.username }
    payload['pass' + 'word'] = crawlPwd.value
    const r = await api.crawlElements(pid, payload)
    jobId.value = r.job_id; jobVisible.value = true; jobStatus.value = 'running'
    jobMessage.value = ''; currentUrl.value = ''; currentView.value = ''
    pagesDone.value = 0; elementsDone.value = 0
    logLines.value = []; seenEvents = 0; lastPagesDone = -1; finalized = false
    startTimer()
    pushLog('任务已创建，正在获取进度…', 'dim')
    pollOnce(r.job_id)
    stopWatching()
    pollTimer = setInterval(() => pollOnce(r.job_id), 1500)
    watchStream(r.job_id).catch(() => { /* 流不可用时轮询兜底 */ })
  } catch (e: any) { startErr.value = e.message }
  starting.value = false
}
async function stopCrawl() {
  try { await api.crawlCancel(pid, jobId.value); pushLog('已请求停止，正在结束…', 'dim'); pollOnce(jobId.value) }
  catch (e: any) { pushLog('停止失败：' + e.message, 'err') }
}
async function load() {
  const r = await api.elements(pid)
  pages.value = r.pages || []
  sharedGroupsData.value = r.shared_groups || []
  try {
    const dr = await api.desktopElements(pid)
    desktopPages.value = dr.pages || []
  } catch {
    desktopPages.value = []
  }
  if (sharedBase.value && !sharedGroupsData.value.some(g => g.base === sharedBase.value)) sharedBase.value = ''
  if (!sharedBase.value && !pages.value.some(p => p.id === currentPageId.value)) {
    currentPageId.value = pages.value.length ? pages.value[0].id : 0
    groupSel.value = {}
  }
  nextTick(() => {
    if (!treeRef.value) return
    if (sharedBase.value) treeRef.value.setCurrentKey('shared|' + sharedBase.value)
    else { const k = pageKeyMap.value[currentPageId.value]; if (k) treeRef.value.setCurrentKey(k) }
  })
}

const desktopPages = ref<any[]>([])
const poDlg = ref(false)
const poLang = ref('python')
const poPageId = ref<number | undefined>(undefined)
const poCode = ref('')
async function openPoExport(pageId?: number) {
  poPageId.value = pageId || currentPage.value?.id || desktopPages.value[0]?.id
  poDlg.value = true
  await fetchPoCode()
}
async function fetchPoCode() {
  poCode.value = ''
  try {
    const r = await api.exportPageObject(pid, poPageId.value, poLang.value)
    if (r.code) poCode.value = r.code
    else if (r.page_objects?.length) poCode.value = r.page_objects.map((x: any) => x.code).join('\n\n')
    else poCode.value = '// 当前项目暂无已采集的页面元素'
  } catch (e: any) {
    poCode.value = '// 导出失败：' + e.message
  }
}
async function copyPoCode() {
  try {
    await navigator.clipboard.writeText(poCode.value)
    ElMessage.success('Page Object 代码已复制到剪贴板')
  } catch {
    ElMessage.error('复制失败')
  }
}

const desktopDlg = ref(false)
const deskBusy = ref(false)
const deskForm = ref({
  platform: 'macos',
  app_name: 'DesktopApp',
  page_name: 'MainWindow',
  controlsJson: '[\n  {"name": "播放按钮", "role": "AXButton", "identifier": "btn_play", "title": "播放"},\n  {"name": "搜索输入框", "role": "AXTextField", "identifier": "input_search", "title": "搜索"}\n]',
})
function openDesktopDlg() {
  desktopDlg.value = true
}
async function submitDesktopElements() {
  deskBusy.value = true
  try {
    const controls = JSON.parse(deskForm.value.controlsJson)
    const r = await api.captureDesktopElements(pid, {
      platform: deskForm.value.platform,
      app_name: deskForm.value.app_name,
      page_name: deskForm.value.page_name,
      controls,
    })
    ElMessage.success(`已采集 ${r.elements} 个桌面控件`)
    desktopDlg.value = false
    await load()
  } catch (e: any) {
    ElMessage.error('采集失败：' + e.message)
  } finally {
    deskBusy.value = false
  }
}
async function generate() {
  try {
    const r = await api.generateCaseFromElements(pid, { element_ids: selected.value, page_name: pageName.value, title: title.value, language: genLanguage.value })
    isErr.value = false
    msg.value = `已生成用例 ${r.code}（用了 ${r.elements_used} 个元素），正在打开…`
    router.push('/testcase/' + r.testcase_id)
  } catch (e: any) { isErr.value = true; msg.value = e.message }
}
async function generateWholePage() {
  if (!currentPage.value) return
  try {
    const r = await api.generateCaseFromElements(pid, { page_id: currentPage.value.id, page_name: pageName.value, title: title.value, language: genLanguage.value })
    isErr.value = false
    msg.value = `已用整页元素生成用例 ${r.code}（${r.elements_used} 个元素），正在打开…`
    router.push('/testcase/' + r.testcase_id)
  } catch (e: any) { isErr.value = true; msg.value = e.message }
}
async function removePage() {
  if (!currentPage.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除页面「${currentPage.value.name || currentPage.value.url}」及其 ${currentPage.value.count} 个元素吗？只删这一页，不影响其他页面。`,
      '删除页面', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  try {
    const r = await api.deleteElementPage(pid, currentPage.value.id)
    msg.value = `已删除该页及其 ${r.deleted_elements} 个元素`
    isErr.value = false
    currentPageId.value = 0
    await load()
  } catch (e: any) { isErr.value = true; msg.value = e.message }
}
async function copyToken() {
  try { await navigator.clipboard.writeText(getToken()); msg.value = 'Token 已复制，去插件弹窗里粘贴保存即可'; isErr.value = false }
  catch { msg.value = '复制失败，请手动从浏览器 localStorage 的 platform_token 复制'; isErr.value = true }
}
onMounted(load)
onUnmounted(() => { stopTimer(); stopWatching(); if (shotUrl.value) URL.revokeObjectURL(shotUrl.value) })
</script>

<style scoped>
.crawler { margin-bottom: 18px; }
.crawlform { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.cf { flex: 1; min-width: 150px; }
.cf.narrow { flex: 0 0 128px; min-width: 110px; }
.cf label { display: block; font-size: 12px; font-weight: 600; color: var(--ink-2); margin-bottom: 6px; }
.jobpanel { margin-top: 16px; padding-top: 16px; box-shadow: inset 0 1px 0 var(--line-soft); }
.jstats { display: flex; align-items: center; gap: 22px; flex-wrap: wrap; }
.jstat b { font-size: 22px; font-weight: 650; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
.jstat span { font-size: 11.5px; color: var(--ink-3); margin-left: 6px; }
.jcurrent {
  display: flex; align-items: center; gap: 8px; margin-top: 10px; padding: 9px 12px;
  border-radius: 10px; background: var(--brand-soft); color: var(--brand-ink); font-size: 12.5px;
  word-break: break-all;
}
.jcurrent b { font-weight: 600; }
.spin {
  width: 12px; height: 12px; border-radius: 50%; border: 2px solid rgba(26,115,232,.3);
  border-top-color: var(--brand); animation: spin .8s linear infinite; flex-shrink: 0;
}
.crawl-log {
  margin-top: 10px; max-height: 190px; overflow-y: auto; border-radius: 10px;
  background: var(--surface-2); padding: 10px 12px; font-size: 12.5px; line-height: 1.9;
  color: var(--ink-2); font-family: "SF Mono", ui-monospace, monospace;
}
.crawl-log .dim { color: var(--ink-3); }
.crawl-log .ok { color: var(--ok-ink); }
.crawl-log .err { color: var(--danger); }

.library { padding: 0; overflow: hidden; }
.lib-layout { display: flex; align-items: stretch; }
.lib-nav {
  width: 292px; flex: none; padding: 18px 14px; background: var(--surface-2);
  max-height: 760px; overflow-y: auto;
}
.navhead {
  display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
  font-size: 12px; font-weight: 600; color: var(--ink-3); letter-spacing: .02em;
  margin: 0 4px 10px;
}
.tree-label { font-size: 13px; }
.tree-count { margin-left: 8px; }
.lib-detail { flex: 1; min-width: 0; padding: 20px 22px; }
.detail-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 14px; }
.dcrumb { font-size: 17px; font-weight: 650; letter-spacing: -.015em; color: var(--ink); word-break: break-all; }
.durl { font-size: 12px; color: var(--ink-3); word-break: break-all; margin-top: 3px; line-height: 1.6; }
.genbar {
  display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap;
  padding: 14px; border-radius: 12px; background: var(--surface-2);
}
.gfield { flex: 1; min-width: 140px; }
.gfield.narrow { flex: 0 0 170px; }
.gfield label { display: block; font-size: 11.5px; font-weight: 600; color: var(--ink-3); margin-bottom: 5px; }
.gswitch { display: flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--ink-2); padding-bottom: 6px; }
.stateblock { margin: 0 0 14px; }
.state-tabs {
  display: flex; align-items: center; gap: 6px; overflow-x: auto; padding-bottom: 2px;
}
.st-label { font-size: 11.5px; color: var(--ink-3); flex-shrink: 0; margin-right: 2px; }
.st-btn {
  flex-shrink: 0; height: 26px; padding: 0 11px; border: none; border-radius: 99px;
  background: var(--fill-2); color: var(--ink-2); font-family: inherit; font-size: 12px;
  font-weight: 500; cursor: pointer; transition: all .16s var(--ease); white-space: nowrap;
}
.st-btn:hover { background: var(--fill); color: var(--ink); }
.st-btn.on { background: var(--brand); color: #fff; font-weight: 590; }
.state-note { font-size: 11.5px; color: var(--ink-3); line-height: 1.5; margin: 6px 2px 0; }
.shot-panel { margin: 0 0 14px; }
.shot-wrap {
  position: relative; width: 100%; max-height: 44vh; overflow: auto; border-radius: 12px;
  background: var(--fill-2); box-shadow: inset 0 0 0 1px var(--line);
}
.shot-img { display: block; width: 100%; }
.marker {
  position: absolute; transform: translate(-50%, -50%); min-width: 19px; height: 19px; padding: 0 3px;
  border-radius: 10px; background: rgba(26,115,232,.9); color: #fff; font-size: 11px; font-weight: 600;
  line-height: 19px; text-align: center; cursor: pointer; border: 1.5px solid #fff;
  box-shadow: 0 1px 4px rgba(0,0,0,.25); z-index: 2; transition: transform .16s var(--ease);
}
.marker:hover { transform: translate(-50%, -50%) scale(1.15); }
.marker.active { background: var(--danger); transform: translate(-50%, -50%) scale(1.35); z-index: 3; }
.shot-note { font-size: 11.5px; color: var(--ink-3); line-height: 1.65; margin-top: 8px; }
.num-badge {
  display: inline-block; min-width: 20px; height: 20px; padding: 0 4px; border-radius: 6px;
  background: var(--brand-soft); color: var(--brand-ink); font-size: 11px; font-weight: 650;
  line-height: 20px; text-align: center;
}
.region-block { margin-top: 16px; }
.region-title {
  font-size: 12px; font-weight: 650; color: var(--ink-2); letter-spacing: .02em;
  padding: 0 2px 6px;
}
:deep(.row-active td) { background: rgba(255,59,48,.06) !important; }
:deep(.row-covered td) { opacity: .45; }
@media (max-width: 1100px) {
  .lib-layout { flex-direction: column; }
  .lib-nav { width: auto; max-height: 280px; }
}
</style>
