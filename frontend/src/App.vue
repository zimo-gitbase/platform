<template>
  <router-view v-if="route.path === '/login'" />
  <div class="shell" v-else>
    <header class="appbar">
      <div class="brandwrap">
        <div class="logo"><el-icon :size="19"><CircleCheckFilled /></el-icon></div>
        <div class="brand">智能测试平台</div>
        <el-tag size="small" effect="plain" class="envtag">本地环境</el-tag>
      </div>
      <div class="appbar-right">
        <el-button type="primary" size="small" @click="assistantOpen = true">🤖 AI 助手</el-button>
        <span class="healthdot" :class="{ ok: store.healthOk }"></span>
        <span class="healthtext">{{ store.healthOk ? '后端服务正常' : '后端未连接' }}</span>
        <el-avatar :size="30" class="avatar">{{ (username || 'S').charAt(0).toUpperCase() }}</el-avatar>
        <span class="owner">{{ username || 'Steven' }}</span>
        <el-tag size="small">Owner</el-tag>
        <el-button text size="small" @click="logout">退出</el-button>
      </div>
    </header>
    <div class="body">
      <aside class="side">
        <div class="switcher-label">当前项目</div>
        <el-select v-model="currentIdModel" placeholder="选择项目" class="switcher" @change="onSwitch">
          <el-option v-for="p in store.projects" :key="p.id" :label="p.key + ' · ' + p.name" :value="p.id" />
        </el-select>
        <nav class="nav">
          <router-link to="/" class="navitem" :class="{ active: route.path === '/' }">
            <el-icon><Odometer /></el-icon>工作台
          </router-link>
          <div class="navgroup">测试资产</div>
          <router-link v-if="cid" :to="'/discovery/' + cid" class="navitem" :class="{ active: route.path.startsWith('/discovery') }">
            <el-icon><Connection /></el-icon>接口发现
          </router-link>
          <router-link v-if="cid" :to="'/plans/' + cid" class="navitem" :class="{ active: route.path.startsWith('/plans') }">
            <el-icon><List /></el-icon>测试计划
          </router-link>
          <router-link v-if="cid" :to="'/elements/' + cid" class="navitem" :class="{ active: route.path.startsWith('/elements') }">
            <el-icon><Grid /></el-icon>元素库
          </router-link>
          <router-link v-if="cid" :to="'/testdata/' + cid" class="navitem" :class="{ active: route.path.startsWith('/testdata') }">
            <el-icon><Coin /></el-icon>数据工厂
          </router-link>
          <router-link v-if="cid" :to="'/pipeline/' + cid" class="navitem" :class="{ active: route.path.startsWith('/pipeline') }">
            <el-icon><Promotion /></el-icon>全流程测试
          </router-link>
          <div class="navgroup">质量视图</div>
          <router-link v-if="cid" :to="'/matrix/' + cid" class="navitem" :class="{ active: route.path.startsWith('/matrix') }">
            <el-icon><Share /></el-icon>追溯矩阵
          </router-link>
          <router-link v-if="cid" :to="'/report/' + cid" class="navitem" :class="{ active: route.path.startsWith('/report') }">
            <el-icon><DataAnalysis /></el-icon>测试报告
          </router-link>
          <router-link v-if="cid" :to="'/security/' + cid" class="navitem" :class="{ active: route.path.startsWith('/security') }">
            <el-icon><Lock /></el-icon>安全扫描
          </router-link>
          <router-link v-if="cid" :to="'/perf/' + cid" class="navitem" :class="{ active: route.path.startsWith('/perf') }">
            <el-icon><Odometer /></el-icon>性能检查
          </router-link>
          <router-link v-if="cid" :to="'/chaos/' + cid" class="navitem" :class="{ active: route.path.startsWith('/chaos') }">
            <el-icon><Warning /></el-icon>故障演练
          </router-link>
          <p v-if="!cid" class="navhint">先在工作台新建一个项目，这里会出现全部功能导航。</p>
        </nav>
        <div class="side-note">
          <p><b>主流程</b></p>
          <p>导需求 → 建用例 / 智能生成 → 生成代码 → 执行 → BUG 与报告</p>
        </div>
      </aside>
      <main class="main"><router-view /></main>
    </div>
    <AssistantDrawer v-model="assistantOpen" :project-id="cid" :project-label="currentProjectLabel" />
  </div>
</template>
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { usePlatformStore } from './store'
import { api, clearSession } from './api'
import AssistantDrawer from './components/AssistantDrawer.vue'
const store = usePlatformStore()
const route = useRoute(); const router = useRouter()
const cid = computed(() => store.currentId)
const assistantOpen = ref(false)
const currentProjectLabel = computed(() => {
  const p = store.projects.find((x: any) => x.id === store.currentId)
  return p ? `${p.key} · ${p.name}` : ''
})
const currentIdModel = computed({
  get: () => store.currentId,
  set: (v: number) => store.select(v),
})
function onSwitch() { if (route.path !== '/') router.push('/') }
const username = ref(localStorage.getItem('platform_username') || '')
watch(() => route.path, () => { username.value = localStorage.getItem('platform_username') || '' })
async function logout() {
  try { await api.authLogout() } catch { /* 令牌已失效时直接清理 */ }
  clearSession(); router.push('/login')
}
onMounted(async () => { await store.checkHealth(); try { await store.loadProjects() } catch { /* 后端未连接时保持空列表 */ } })
</script>
<style scoped>
.shell { min-height: 100vh; display: flex; flex-direction: column; background: #f8f9fa; }
.appbar { height: 58px; background: #fff; display: flex; align-items: center; justify-content: space-between;
  padding: 0 20px; border-bottom: 1px solid #e8eaed; position: sticky; top: 0; z-index: 20; }
.brandwrap { display: flex; align-items: center; gap: 11px; }
.logo { width: 34px; height: 34px; border-radius: 9px; background: #1a73e8; color: #fff;
  display: flex; align-items: center; justify-content: center; box-shadow: 0 1px 3px rgba(26,115,232,.4); }
.brand { font-size: 17px; font-weight: 500; color: #202124; }
.envtag { margin-left: 2px; }
.appbar-right { display: flex; align-items: center; gap: 8px; font-size: 13px; color: #3c4043; }
.healthdot { width: 9px; height: 9px; border-radius: 50%; background: #d93025; display: inline-block; }
.healthdot.ok { background: #188038; box-shadow: 0 0 0 3px rgba(24,128,56,.15); }
.healthtext { margin-right: 10px; color: #5f6368; }
.avatar { background: #1a73e8; color: #fff; font-weight: 600; }
.owner { font-weight: 500; }
.body { flex: 1; display: flex; align-items: stretch; }
.side { width: 224px; background: #fff; border-right: 1px solid #e8eaed; padding: 16px 12px; flex-shrink: 0; }
.switcher-label { font-size: 11.5px; color: #80868b; letter-spacing: .6px; margin: 0 4px 6px; }
.switcher { width: 100%; }
.nav { margin-top: 18px; display: flex; flex-direction: column; gap: 2px; }
.navgroup { font-size: 11.5px; color: #80868b; letter-spacing: .6px; margin: 14px 10px 5px; }
.navitem { display: flex; align-items: center; gap: 10px; padding: 9px 12px; border-radius: 999px;
  color: #3c4043; font-size: 14px; font-weight: 500; }
.navitem:hover { background: #f1f3f4; text-decoration: none; }
.navitem.active { background: #e8f0fe; color: #1967d2; }
.navhint { font-size: 12.5px; color: #80868b; line-height: 1.6; padding: 0 10px; }
.side-note { margin-top: 20px; background: #f8f9fa; border-radius: 12px; padding: 12px 14px;
  font-size: 12.5px; color: #3c4043; line-height: 1.65; }
.side-note p { margin: 3px 0; }
.main { flex: 1; padding: 24px 28px; min-width: 0; }
</style>
