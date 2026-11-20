<template>
  <div class="loginwrap">
    <div class="hero-side">
      <div class="hero-inner">
        <div class="hero-brand">
          <div class="logo"><el-icon :size="17"><CircleCheckFilled /></el-icon></div>
          <span>{{ t('login.brand') }}</span>
        </div>
        <h1 class="hero-title">{{ t('login.heroLine1') }}<br />{{ t('login.heroLine2') }}</h1>
        <p class="hero-sub">{{ t('login.heroSub') }}</p>

        <ul class="features">
          <li v-for="f in features" :key="f">
            <span class="tick"><el-icon :size="10"><Check /></el-icon></span>{{ f }}
          </li>
        </ul>

        <div class="hero-facts">
          <div class="fact"><b>3</b><span>{{ t('login.factTrace') }}</span></div>
          <div class="fact"><b>5</b><span>{{ t('login.factEngines') }}</span></div>
          <div class="fact"><b>8</b><span>{{ t('login.factStages') }}</span></div>
        </div>
      </div>
      <div class="hero-glow"></div>
    </div>

    <div class="form-side">
      <div class="form-card">
        <div class="login-lang">
          <button class="langbtn" :class="{ on: lang === 'zh' }" @click="setLang('zh')">中</button>
          <span class="langsep">/</span>
          <button class="langbtn" :class="{ on: lang === 'en' }" @click="setLang('en')">EN</button>
        </div>
        <div class="fc-head">
          <h2>{{ setupMode ? t('login.setupTitle') : t('login.loginTitle') }}</h2>
          <p class="fc-sub">{{ setupMode ? t('login.setupSub') : t('login.loginSub') }}</p>
        </div>

        <el-form label-position="top" @submit.prevent>
          <el-form-item :label="t('login.username')">
            <el-input v-model="username" size="large" :placeholder="t('login.usernamePh')" autocomplete="username" @keyup.enter="submit" />
          </el-form-item>
          <el-form-item :label="t('login.password')">
            <el-input v-model="password" size="large" type="password" show-password :placeholder="t('login.passwordPh')"
                      autocomplete="current-password" @keyup.enter="submit" />
          </el-form-item>
          <button class="submit" :class="{ busy }" :disabled="busy" @click="submit">
            <span v-if="!busy">{{ setupMode ? t('login.submitSetup') : t('login.submitLogin') }}</span>
            <span v-else class="spin"></span>
          </button>
        </el-form>

        <div v-if="err" class="callout danger" style="margin-top:14px">
          <el-icon class="ico"><WarningFilled /></el-icon>{{ err }}
        </div>
        <p class="fc-foot">{{ t('login.footer') }}</p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api, saveSession } from '../api'
import { t, lang, setLang } from '../i18n'
import { CircleCheckFilled, WarningFilled, Check } from '@element-plus/icons-vue'

const router = useRouter()
const username = ref(''); const password = ref('')
const setupMode = ref(false); const busy = ref(false); const err = ref('')
// 三条卖点跟着语言走：computed 里调 t()，切换语言即时生效
const features = computed(() => [t('login.f1'), t('login.f2'), t('login.f3')])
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
.loginwrap {
  min-height: 100vh; display: flex; align-items: stretch;
  background: #f5f5f7;
}
.hero-side {
  flex: 1 1 58%; position: relative; overflow: hidden;
  display: flex; align-items: center; padding: 64px 72px;
}
.hero-glow {
  position: absolute; width: 620px; height: 620px; right: -160px; top: -220px; border-radius: 50%;
  background: radial-gradient(circle, rgba(0, 122, 255, .16), transparent 65%);
  filter: blur(20px); pointer-events: none;
}
.hero-glow::after {
  content: ''; position: absolute; left: -420px; top: 520px; width: 520px; height: 520px; border-radius: 50%;
  background: radial-gradient(circle, rgba(175, 82, 222, .10), transparent 65%);
}
.hero-inner { position: relative; z-index: 1; max-width: 520px; animation: fadeUp .5s var(--ease-out) both; }
.hero-brand {
  display: flex; align-items: center; gap: 9px; font-size: 13px; font-weight: 600;
  color: var(--ink-2); letter-spacing: -.01em;
}
.logo {
  width: 26px; height: 26px; border-radius: 7px; display: grid; place-items: center;
  background: linear-gradient(180deg, #339cff, #007aff); color: #fff;
  box-shadow: 0 1px 2px rgba(0, 0, 0, .17), inset 0 .5px 0 rgba(255, 255, 255, .45);
}
.hero-title {
  font-size: 46px; line-height: 1.1; letter-spacing: -.035em; font-weight: 700;
  color: var(--ink); margin: 34px 0 14px;
}
.hero-sub { font-size: 16px; line-height: 1.5; color: var(--ink-2); margin: 0; letter-spacing: -.01em; }
.features { list-style: none; margin: 30px 0 0; padding: 0; display: flex; flex-direction: column; gap: 11px; }
.features li { display: flex; align-items: center; gap: 10px; font-size: 14px; color: var(--ink-2); }
.tick {
  width: 18px; height: 18px; border-radius: 50%; display: grid; place-items: center;
  background: var(--brand); color: #fff; flex-shrink: 0;
}
.hero-facts {
  display: flex; gap: 44px; margin-top: 44px; padding-top: 28px;
  border-top: .5px solid var(--line);
}
.fact b { display: block; font-size: 27px; font-weight: 700; letter-spacing: -.03em; color: var(--ink); }
.fact span { font-size: 12px; color: var(--ink-3); }

.form-side {
  flex: 1 1 42%; display: flex; align-items: center; justify-content: center;
  padding: 48px 40px; background: var(--surface);
  border-left: .5px solid var(--line-soft);
}
.form-card { width: 372px; max-width: 100%; animation: fadeUp .45s var(--ease-out) .05s both; }
.login-lang {
  display: inline-flex; align-items: center; gap: 2px; margin-bottom: 12px;
  padding: 2px 6px; border-radius: 99px; background: rgba(120,120,128,.10);
}
.langbtn {
  border: none; background: transparent; cursor: pointer; padding: 2px 6px; border-radius: 6px;
  color: var(--ink-3); font-size: 11.5px; font-weight: 600; font-family: inherit;
  transition: background .15s var(--ease), color .15s var(--ease);
}
.langbtn:hover { background: rgba(0,0,0,.05); color: var(--ink); }
.langbtn.on { background: #fff; color: var(--brand-ink); box-shadow: 0 0 0 .5px rgba(60,60,67,.14); }
.langsep { color: var(--ink-4); font-size: 10.5px; }
.fc-head { margin-bottom: 26px; }
.fc-head h2 { font-size: 27px; font-weight: 700; letter-spacing: -.03em; margin: 0; }
.fc-sub { font-size: 13.5px; color: var(--ink-2); margin: 6px 0 0; line-height: 1.5; }
.submit {
  width: 100%; height: 46px; margin-top: 6px; border: none; border-radius: 12px; cursor: pointer;
  font-size: 15.5px; font-weight: 590; color: #fff; font-family: inherit;
  background: var(--brand);
  transition: background .16s var(--ease), transform .12s var(--ease);
  display: grid; place-items: center;
}
.submit:hover:not(:disabled) { background: var(--brand-hover); }
.submit:active:not(:disabled) { background: var(--brand-press); transform: scale(.99); }
.submit:disabled { opacity: .6; cursor: default; }
.spin {
  width: 17px; height: 17px; border-radius: 50%; border: 2px solid rgba(255,255,255,.4);
  border-top-color: #fff; animation: spin .7s linear infinite;
}
.fc-foot { margin-top: 22px; font-size: 11.5px; color: var(--ink-3); line-height: 1.55; }
@media (max-width: 960px) {
  .hero-side { display: none; }
  .form-side { flex: 1; border-left: none; }
}
</style>
