<template>
  <div class="loginwrap">
    <div class="hero-side">
      <div class="hero-inner">
        <div class="hero-brand">
          <div class="logo"><el-icon :size="20"><CircleCheckFilled /></el-icon></div>
          <span>智能测试平台</span>
        </div>
        <h1 class="hero-title">从需求到结论，<br />一条流水线跑完。</h1>
        <p class="hero-sub">解析 → 用例 → 生成 → 执行 → 缺陷 → 报告，全程可追溯。</p>
        <div class="hero-flow">
          <span v-for="(s, i) in flow" :key="s" class="fstep">
            <i>{{ i + 1 }}</i>{{ s }}
          </span>
        </div>
        <div class="hero-facts">
          <div class="fact"><b>3</b><span>向追溯</span></div>
          <div class="fact"><b>5</b><span>安全引擎</span></div>
          <div class="fact"><b>8</b><span>阶段全流程</span></div>
        </div>
      </div>
      <div class="hero-glow"></div>
    </div>

    <div class="form-side">
      <div class="form-card">
        <div class="fc-head">
          <div class="fc-logo"><el-icon :size="18"><CircleCheckFilled /></el-icon></div>
          <div>
            <h2>{{ setupMode ? '创建 Owner 账号' : '登录' }}</h2>
            <p class="fc-sub">{{ setupMode ? '系统还没有账号，第一个账号自动成为 Owner。' : '使用你的平台账号继续。' }}</p>
          </div>
        </div>

        <el-form label-position="top" @submit.prevent>
          <el-form-item label="用户名">
            <el-input v-model="username" size="large" placeholder="如 steven" autocomplete="username" @keyup.enter="submit" />
          </el-form-item>
          <el-form-item label="密码">
            <el-input v-model="password" size="large" type="password" show-password placeholder="至少 6 位"
                      autocomplete="current-password" @keyup.enter="submit" />
          </el-form-item>
          <button class="submit" :class="{ busy }" :disabled="busy" @click="submit">
            <span v-if="!busy">{{ setupMode ? '创建并登录' : '登录' }}</span>
            <span v-else class="spin"></span>
          </button>
        </el-form>

        <div v-if="err" class="callout danger"><el-icon class="ico"><WarningFilled /></el-icon>{{ err }}</div>
        <p class="fc-foot">登录状态保存在本机浏览器；接口令牌只以 SHA-256 形式存于服务端。</p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api, saveSession } from '../api'
import { CircleCheckFilled, WarningFilled } from '@element-plus/icons-vue'

const router = useRouter()
const username = ref(''); const password = ref('')
const setupMode = ref(false); const busy = ref(false); const err = ref('')
const flow = ['解析需求', '发现接口', '生成用例', '执行回归', '出报告']
onMounted(async () => {
  try {
    const me = await api.authMe()
    setupMode.value = !!me.setup_needed
    if (!me.auth_required && !me.setup_needed) router.replace('/')
  } catch { /* 后端未连接时留在登录页显示错误 */ }
})
async function submit() {
  err.value = ''; busy.value = true
  try {
    const r = setupMode.value
      ? await api.authSetup(username.value || 'steven', password.value)
      : await api.authLogin(username.value, password.value)
    saveSession(r.token, r.username)
    router.replace('/')
  } catch (e: any) { err.value = e.message } finally { busy.value = false }
}
</script>

<style scoped>
.loginwrap { min-height: 100vh; display: flex; background: var(--surface); }
.hero-side {
  flex: 1 1 540px; position: relative; overflow: hidden; display: flex; align-items: center;
  background: linear-gradient(150deg, #0d1b33 0%, #12315e 42%, #1a4f9c 100%);
  color: #fff; padding: 56px;
}
.hero-glow {
  position: absolute; width: 720px; height: 720px; right: -220px; bottom: -320px; border-radius: 50%;
  background: radial-gradient(circle, rgba(90,160,255,.45), transparent 62%); filter: blur(10px);
  animation: floatGlow 12s ease-in-out infinite alternate;
}
@keyframes floatGlow { from { transform: translate3d(0,0,0) scale(1); } to { transform: translate3d(-40px,-30px,0) scale(1.08); } }
.hero-inner { position: relative; z-index: 1; max-width: 460px; animation: fadeUp .6s var(--ease-out) both; }
.hero-brand { display: flex; align-items: center; gap: 11px; font-size: 15px; font-weight: 600; letter-spacing: .02em; opacity: .92; }
.logo {
  width: 36px; height: 36px; border-radius: 11px; display: grid; place-items: center;
  background: rgba(255,255,255,.14); box-shadow: inset 0 1px 0 rgba(255,255,255,.3);
  backdrop-filter: blur(4px);
}
.hero-title { color: #fff; font-size: 42px; line-height: 1.24; letter-spacing: -.03em; font-weight: 650; margin: 40px 0 16px; }
.hero-sub { color: rgba(255,255,255,.74); font-size: 14.5px; line-height: 1.75; color: rgba(255,255,255,.72); margin: 0; }
.hero-flow { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 32px; }
.fstep {
  display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; color: rgba(255,255,255,.9);
  padding: 6px 12px 6px 7px; border-radius: 99px; background: rgba(255,255,255,.08);
  box-shadow: inset 0 0 0 1px rgba(255,255,255,.1);
}
.fstep i {
  width: 18px; height: 18px; border-radius: 50%; display: grid; place-items: center; font-style: normal;
  font-size: 10px; font-weight: 700; background: rgba(255,255,255,.16); color: #fff;
}
.hero-facts { display: flex; gap: 36px; margin-top: 44px; padding-top: 28px; box-shadow: inset 0 1px 0 rgba(255,255,255,.12); }
.fact b { display: block; font-size: 26px; font-weight: 650; letter-spacing: -.02em; }
.fact span { font-size: 12px; color: rgba(255,255,255,.6); }

.form-side { flex: 1 1 420px; min-width: 400px; display: flex; align-items: center; justify-content: center; padding: 40px 32px; background: var(--surface); }
.form-card { width: 380px; max-width: 100%; animation: fadeUp .5s var(--ease-out) .06s both; }
.fc-head { display: flex; gap: 12px; align-items: flex-start; margin-bottom: 26px; }
.fc-logo {
  width: 38px; height: 38px; border-radius: 11px; display: grid; place-items: center; flex-shrink: 0;
  background: linear-gradient(160deg, #4a96f4, var(--brand)); color: #fff;
  box-shadow: 0 2px 4px rgba(26,115,232,.3), inset 0 1px 0 rgba(255,255,255,.35);
}
.fc-head h2 { font-size: 21px; font-weight: 650; letter-spacing: -.02em; margin: 0; }
.fc-sub { font-size: 13px; color: var(--ink-2); margin: 4px 0 0; line-height: 1.6; }
.submit {
  width: 100%; height: 44px; margin-top: 6px; border: none; border-radius: 11px; cursor: pointer;
  font-size: 14.5px; font-weight: 600; color: #fff; font-family: inherit;
  background: linear-gradient(180deg, #3a8bf0, var(--brand));
  box-shadow: 0 2px 4px rgba(26,115,232,.25), 0 12px 24px -12px rgba(26,115,232,.75);
  transition: transform .14s var(--ease), box-shadow .2s var(--ease);
  display: grid; place-items: center;
}
.submit:hover:not(:disabled) { background: linear-gradient(180deg, #4a96f4, #1871e0); }
.submit:active:not(:disabled) { transform: translateY(1px); box-shadow: 0 1px 2px rgba(26,115,232,.3); }
.submit:disabled { opacity: .8; cursor: progress; }
.spin { width: 17px; height: 17px; border-radius: 50%; border: 2px solid rgba(255,255,255,.4); border-top-color: #fff; animation: spin .7s linear infinite; }
.callout { margin-top: 14px; }
.fc-foot { margin-top: 22px; font-size: 11.5px; color: var(--ink-3); line-height: 1.7; }
@media (max-width: 860px) {
  .hero-side { display: none; }
  .form-side { flex: 1; }
}
</style>
