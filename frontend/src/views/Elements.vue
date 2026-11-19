<template>
  <div>
    <PageHeader crumb="准备资产 · 元素库" title="元素库"
      sub="按被测网站的结构组织：左侧导航树切换视图；页头 / 导航这类每个页面都有的部分归入「全局框架」只存一份；元素带文字说明，并可在截图上按编号定位。">
      <el-button @click="copyToken"><el-icon><Key /></el-icon>复制登录 Token</el-button>
      <el-button type="danger" plain :disabled="!pages.length" @click="removeAll">
        <el-icon><Delete /></el-icon>删除全部元素
      </el-button>
    </PageHeader>

    <!-- ============ 自动抓取 ============ -->
    <div class="panel crawler">
      <div class="panel-head">
        <div class="left">
          <span class="panel-title">自动抓取</span>
          <span class="section-sub">平台自己驱动浏览器，逐个点开菜单与页签</span>
        </div>
        <el-tag v-if="jobVisible" size="small" :type="statusTagType">{{ statusLabel }}</el-tag>
      </div>
      <div class="crawlform">
        <div class="cf">
          <label>入口地址</label>
          <el-input v-model="crawl.url" placeholder="http://127.0.0.1:9000" />
        </div>
        <div class="cf">
          <label>登录账号</label>
          <el-input v-model="crawl.username" placeholder="没有登录可留空" />
        </div>
        <div class="cf">
          <label>登录密码</label>
          <el-input v-model="crawlPwd" type="password" show-password placeholder="没有登录可留空" />
        </div>
        <div class="cf narrow">
          <label>最多页数</label>
          <el-input-number v-model="crawl.maxPages" :min="1" :max="100" controls-position="right" />
        </div>
        <div class="cf narrow">
          <label>超时（秒）</label>
          <el-input-number v-model="crawl.timeoutSeconds" :min="30" :max="1800" :step="30" controls-position="right" />
        </div>
        <el-button type="primary" @click="startCrawl" :loading="starting" :disabled="jobStatus === 'running'">
          <el-icon><VideoPlay /></el-icon>开始抓取
        </el-button>
      </div>
      <p class="panel-note" style="margin-top:10px">
        有登录页会用上面的账号自动登录，然后像真人一样点击菜单 / 页签 / 按钮，把每个视图单独抓成一页。删除 / 退出 / 保存 / 提交这类危险按钮不会点。首次抓取要下载约 300MB 浏览器环境，建议超时设到 900 秒以上。
      </p>
      <div v-if="startErr" class="callout danger" style="margin-top:10px">{{ startErr }}</div>

      <div v-if="jobVisible" class="jobpanel">
        <div class="jstats">
          <div class="jstat"><b>{{ pagesDone }}</b><span>已抓页数 / 上限 {{ crawl.maxPages }}</span></div>
          <div class="jstat"><b>{{ elementsDone }}</b><span>已入库元素</span></div>
          <div class="jstat"><b>{{ elapsed }}</b><span>秒<template v-if="jobStatus === 'running'"> / 上限 {{ crawl.timeoutSeconds }}</template></span></div>
          <el-button v-if="jobStatus === 'running'" size="small" type="danger" plain @click="stopCrawl">停止抓取</el-button>
        </div>
        <div v-if="jobStatus === 'running'" class="jcurrent">
          <span class="spin"></span>当前视图：<b>{{ currentView || currentUrl || '正在打开浏览器…' }}</b>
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
            <span>网站导航</span>
            <span class="dim">{{ pages.length }} 个视图</span>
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
            <div class="t">还没有页面</div>
            <div class="d">用上方自动抓取，或在目标页面打开浏览器插件同步。</div>
          </div>
        </aside>

        <section class="lib-detail">
          <!-- 全局框架 -->
          <template v-if="sharedSel">
            <div class="detail-head">
              <div>
                <div class="dcrumb">全局框架</div>
                <div class="durl">{{ sharedSel.base }} · {{ sharedSel.count }} 个共有元素 · 只存一份，各视图默认不重复显示</div>
              </div>
            </div>
            <div class="genbar">
              <div class="gfield"><label>页面类名</label><el-input v-model="pageName" placeholder="如 Layout" /></div>
              <div class="gfield"><label>用例标题</label><el-input v-model="title" placeholder="留空自动生成" /></div>
              <el-button type="primary" :disabled="!selected.length" @click="generate">
                <el-icon><MagicStick /></el-icon>用选中元素生成 UI 用例
              </el-button>
            </div>
            <div v-if="msg" :class="['callout', isErr ? 'danger' : 'plain']" style="margin:10px 0">{{ msg }}</div>
            <div v-for="g in regionGroups" :key="g.region" class="region-block">
              <div class="region-title">{{ g.region }}<span class="dim"> · {{ g.elements.length }} 个元素</span></div>
              <el-table :data="g.elements" size="small" :row-class-name="rowClass" @row-click="onRowClick" @selection-change="(s: any[]) => onGroupSelect(g.region, s)">
                <el-table-column type="selection" width="44" />
                <el-table-column label="#" width="52"><template #default="s"><span class="num-badge">{{ numOf(s.row.id) }}</span></template></el-table-column>
                <el-table-column label="说明（这是什么）" min-width="180"><template #default="s">{{ describe(s.row) }}</template></el-table-column>
                <el-table-column label="元素名" min-width="130"><template #default="s">{{ s.row.name }}</template></el-table-column>
                <el-table-column label="最佳定位" min-width="220"><template #default="s"><span class="mono">{{ best(s.row) }}</span></template></el-table-column>
                <el-table-column label="状态" width="92"><template #default="s"><el-tag size="small" :type="s.row.status === 'valid' ? 'success' : 'info'">{{ s.row.status === 'valid' ? '有效' : '已失效' }}</el-tag></template></el-table-column>
              </el-table>
            </div>
          </template>

          <!-- 具体页面 -->
          <template v-else-if="currentPage">
            <div class="detail-head">
              <div>
                <div class="dcrumb">{{ currentPage.name || currentPage.title || '未命名页面' }}</div>
                <div class="durl">{{ currentPage.url }} · 本页内容 {{ ownCount }} 个元素<span v-if="sharedCount">（另有 {{ sharedCount }} 个全局元素已归入「全局框架」）</span><span v-if="currentPage.updated_at"> · 更新于 {{ currentPage.updated_at.slice(0, 19).replace('T', ' ') }}</span></div>
              </div>
              <el-button size="small" type="danger" plain @click="removePage"><el-icon><Delete /></el-icon>删除此页</el-button>
            </div>

            <div v-if="stateGroup.length > 1" class="stateblock">
              <div class="state-tabs">
                <span class="st-label">同页状态</span>
                <button v-for="t in stateGroup" :key="t.id" class="st-btn"
                        :class="{ on: t.id === currentPageId }" @click="selectPage(t.id)">
                  {{ t.id === stateGroup[0].id ? '本页' : stateLabel(t) }}
                </button>
              </div>
              <p class="state-note">弹窗打开时底层页面会被盖住，在这里切换查看本页与每个弹窗各自的截图。</p>
            </div>

            <div v-if="currentPage.has_shot" class="shot-panel">
              <div class="shot-wrap">
                <img v-if="shotUrl" :src="shotUrl" class="shot-img" alt="视图截图" />
                <div v-for="m in markers" :key="m.id" class="marker" :class="{ active: m.id === activeId }"
                     :style="{ left: m.left + '%', top: m.top + '%' }" @click="activate(m.id, true)">{{ m.num }}</div>
              </div>
              <div class="shot-note">
                抓取这一刻的页面截图，编号与下面列表一一对应：点图上的编号，或点列表里的行，就能确认某个元素是哪一个。
                <span v-if="coveredCount">本视图另有 {{ coveredCount }} 个元素被弹窗遮挡（列表里已置灰、不打编号）。</span>
              </div>
            </div>

            <div class="genbar">
              <div class="gfield"><label>页面类名</label><el-input v-model="pageName" placeholder="如 Login" /></div>
              <div class="gfield"><label>用例标题</label><el-input v-model="title" placeholder="留空自动生成" /></div>
              <div class="gfield narrow"><label>代码引擎</label>
                <el-select v-model="genLanguage">
                  <el-option label="TypeScript（Playwright）" value="ts" />
                  <el-option label="Python（pytest）" value="py" />
                </el-select>
              </div>
              <div class="gswitch"><span>显示全局元素</span><el-switch v-model="includeShared" /></div>
              <el-button type="primary" :disabled="!selected.length" @click="generate">
                <el-icon><MagicStick /></el-icon>用选中元素生成
              </el-button>
              <el-button @click="generateWholePage">整页生成用例</el-button>
            </div>
            <div v-if="msg" :class="['callout', isErr ? 'danger' : 'plain']" style="margin:10px 0">{{ msg }}</div>

            <div v-for="g in regionGroups" :key="g.region" class="region-block">
              <div class="region-title">{{ g.region }}<span class="dim"> · {{ g.elements.length }} 个元素</span></div>
              <el-table :data="g.elements" size="small" :row-class-name="rowClass" @row-click="onRowClick" @selection-change="(s: any[]) => onGroupSelect(g.region, s)">
                <el-table-column type="selection" width="44" />
                <el-table-column label="#" width="52"><template #default="s"><span class="num-badge">{{ numOf(s.row.id) }}</span></template></el-table-column>
                <el-table-column label="说明（这是什么）" min-width="180">
                  <template #default="s">
                    <span :id="'elrow-' + s.row.id">{{ describe(s.row) }}</span>
                    <el-tag v-if="s.row.covered" size="small" type="info" style="margin-left:6px">被弹窗遮挡</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="元素名" min-width="130"><template #default="s">{{ s.row.name }}</template></el-table-column>
                <el-table-column label="最佳定位" min-width="220"><template #default="s"><span class="mono">{{ best(s.row) }}</span></template></el-table-column>
                <el-table-column label="状态" width="92"><template #default="s"><el-tag size="small" :type="s.row.status === 'valid' ? 'success' : 'info'">{{ s.row.status === 'valid' ? '有效' : '已失效' }}</el-tag></template></el-table-column>
              </el-table>
            </div>
            <div v-if="!detailRows.length" class="empty">
              <div class="art"><el-icon :size="20"><Grid /></el-icon></div>
              <div class="t">这个页面还没有内容元素</div>
              <div class="d">可能只有全局框架元素，打开上方「显示全局元素」看看。</div>
            </div>
          </template>

          <div v-else class="empty">
            <div class="art"><el-icon :size="22"><Grid /></el-icon></div>
            <div class="t">从左侧选一个视图</div>
            <div class="d">选中后这里会显示该视图的截图、元素列表与生成入口。</div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox, ElMessage } from 'element-plus'
import { api, getToken, fetchPageShot } from '../api'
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
