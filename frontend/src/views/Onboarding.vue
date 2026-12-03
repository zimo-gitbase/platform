<template>
  <div class="onboarding-page">
    <div class="ob-card">
      <div class="ob-copy">
        <span class="eyebrow"><i></i>开始使用</span>
        <h1>还没有项目</h1>
        <p>项目是平台的数据边界：需求、用例、脚本、BUG 与测试报告都挂在项目下。创建你的第一个项目，三步即可启动全自动测试。</p>
        <div class="ob-actions">
          <el-button type="primary" size="large" @click="projDlg = true">
            <el-icon><Plus /></el-icon>创建第一个项目
          </el-button>
        </div>
        <ol class="ob-steps">
          <li><span class="n">1</span><div><b>建项目</b><em>填写项目名称与标识前缀（如 HL、ORD）</em></div></li>
          <li><span class="n">2</span><div><b>导需求 / 扫源码</b><em>自动拆解需求规格书与接口资产</em></div></li>
          <li><span class="n">3</span><div><b>AI Master 一键测试</b><em>自动写用例、生成脚本、执行并输出报告</em></div></li>
        </ol>
      </div>
    </div>

    <el-dialog v-model="projDlg" title="创建第一个项目" width="440px" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="项目名称">
          <el-input v-model="form.name" placeholder="例如：电商核心交易平台" />
        </el-form-item>
        <el-form-item label="项目标识（大写英文/数字）">
          <el-input v-model="form.key" placeholder="例如：ORD" />
        </el-form-item>
        <el-form-item label="项目描述（可选）">
          <el-input v-model="form.description" type="textarea" :rows="2" placeholder="简述被测系统定位" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="projDlg = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createFirstProject">立即创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { api } from '../api'
import { usePlatformStore } from '../store'

const router = useRouter()
const store = usePlatformStore()
const projDlg = ref(false)
const creating = ref(false)
const form = ref({ name: '', key: '', description: '' })

async function createFirstProject() {
  const name = form.value.name.trim()
  const key = form.value.key.trim().toUpperCase()
  if (!name || !key) {
    ElMessage.warning('请填写项目名称和项目标识')
    return
  }
  creating.value = true
  try {
    const res = await api.createProject({ name, key, description: form.value.description.trim() })
    await store.loadProjects()
    const newId = res?.id || res?.project?.id || store.projects[0]?.id
    if (newId) store.select(newId, true)
    ElMessage.success('项目创建成功，正在进入工作台')
    projDlg.value = false
    router.replace('/')
  } catch (e: any) {
    ElMessage.error(e?.message || '创建项目失败')
  } finally {
    creating.value = false
  }
}
</script>

<style scoped>
.onboarding-page {
  position: relative;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px 24px;
  background:
    radial-gradient(760px 460px at 50% 0%, rgba(52, 211, 153, .14), transparent 66%),
    radial-gradient(640px 420px at 82% 92%, rgba(163, 230, 53, .09), transparent 62%),
    transparent;
  overflow: hidden;
}
.ob-card {
  position: relative;
  width: 100%;
  max-width: 700px;
  padding: 48px 54px;
  border-radius: var(--r-xl);
  background: var(--surface);
  border: 1px solid var(--line);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  box-shadow: var(--shadow-lg), inset 0 1px 0 rgba(255, 255, 255, .35);
  animation: fadeUp .5s var(--ease-out) both;
}
.ob-card::before {
  content: ''; position: absolute; top: -1px; left: 36px; right: 36px; height: 1px;
  background: linear-gradient(90deg, transparent, rgba(52, 211, 153, .8), rgba(163, 230, 53, .5), transparent);
}
.eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 4px 12px;
  border-radius: 999px;
  background: var(--brand-soft);
  color: var(--brand-ink);
  border: 1px solid rgba(52, 211, 153, .18);
  font-size: 12px;
  font-weight: 650;
}
.eyebrow i { width: 6px; height: 6px; border-radius: 50%; background: var(--brand); animation: pulseDot 2.4s ease infinite; }
h1 {
  margin: 18px 0 12px; font-size: 38px; font-weight: 780; letter-spacing: -.04em;
  background: linear-gradient(165deg, var(--ink) 30%, color-mix(in srgb, var(--ink) 55%, var(--brand)) 100%);
  -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
}
p { margin: 0 0 26px; font-size: 14.5px; line-height: 1.7; color: var(--ink-2); }
.ob-actions { margin-bottom: 30px; }
.ob-steps { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 14px; }
.ob-steps li { display: flex; align-items: flex-start; gap: 12px; }
.ob-steps .n {
  width: 25px; height: 25px; border-radius: 9px; display: grid; place-items: center;
  background: var(--brand-grad-soft); color: var(--brand-ink);
  border: 1px solid rgba(52, 211, 153, .2);
  font-size: 12px; font-weight: 750; flex-shrink: 0;
}
.ob-steps b { display: block; font-size: 14px; color: var(--ink); margin-bottom: 2px; }
.ob-steps em { font-style: normal; font-size: 12.5px; color: var(--ink-3); }
</style>
