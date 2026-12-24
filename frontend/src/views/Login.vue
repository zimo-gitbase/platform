<template>
  <div class="loginwrap">
    <div class="hero-side">
      <div class="hero-grid" aria-hidden="true"></div>
      <div class="hero-rings" aria-hidden="true"><i></i><i></i><i></i></div>
      <div class="hero-inner">
        <div class="hero-brand">
          <div class="logo"><el-icon :size="17"><CircleCheckFilled /></el-icon></div>
          <span>{{ t('login.brand') }}</span>
          <span class="live-pill"><i></i>LIVE</span>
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
          <h2>{{ setupMode ? t('login.setupTitle') : (resetMode ? t('login.resetTitle') : t('login.loginTitle')) }}</h2>
          <p class="fc-sub">{{ setupMode ? t('login.setupSub') : (resetMode ? t('login.resetSub') : t('login.loginSub')) }}</p>
        </div>

        <el-form label-position="top" @submit.prevent>
          <el-form-item :label="t('login.username')">
            <el-input v-model="username" size="large" :placeholder="t('login.usernamePh')" autocomplete="username" @keyup.enter="submit" />
          </el-form-item>
          <el-form-item :label="resetMode ? t('login.newPassword') : t('login.password')">
            <el-input v-model="password" size="large" type="password" show-password :placeholder="t('login.passwordPh')"
                      :autocomplete="resetMode ? 'new-password' : 'current-password'" @keyup.enter="submit" />
          </el-form-item>
          <div v-if="!setupMode" class="fc-aux">
            <button type="button" class="linkbtn" @click="toggleResetMode">
              {{ resetMode ? t('login.backToLogin') : t('login.forgot') }}
            </button>
          </div>
          <button type="button" class="submit" :class="{ busy }" :disabled="busy" @click="submit">
            <span v-if="!busy">{{ setupMode ? t('login.submitSetup') : (resetMode ? t('login.submitReset') : t('login.submitLogin')) }}</span>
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
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { api, saveSession } from '../api'
import { t, lang, setLang } from '../i18n'
import { CircleCheckFilled, WarningFilled, Check } from '@element-plus/icons-vue'

const router = useRouter()
const username = ref(''); const password = ref('')
const setupMode = ref(false); const resetMode = ref(false); const busy = ref(false); const err = ref('')
// 三条卖点跟着语言走：computed 里调 t()，切换语言即时生效
const features = computed(() => [t('login.f1'), t('login.f2'), t('login.f3')])
let prevHtmlOverflow = ''
let prevBodyOverflow = ''
onMounted(async () => {
  prevHtmlOverflow = document.documentElement.style.overflow
  prevBodyOverflow = document.body.style.overflow
  document.documentElement.style.overflow = 'hidden'
  document.body.style.overflow = 'hidden'
  try {
    const me = await api.authMe()
    setupMode.value = !!me.setup_needed
    if (!me.auth_required && !me.setup_needed) router.replace('/')
  } catch { /* 后端未连接时留在登录页显示错误 */ }
})
onBeforeUnmount(() => {
  document.documentElement.style.overflow = prevHtmlOverflow
  document.body.style.overflow = prevBodyOverflow
})
function toggleResetMode() {
  resetMode.value = !resetMode.value
  password.value = ''
  err.value = ''
}
async function submit() {
  if (busy.value) return
  err.value = ''; busy.value = true
  try {
    const r = setupMode.value
      ? await api.authSetup(username.value || 'steven', password.value)
      : resetMode.value
        ? await api.authResetPassword(username.value, password.value)
        : await api.authLogin(username.value, password.value)
    saveSession(r.token, r.username)
    router.replace('/')
  } catch (e: any) { err.value = e.message } finally { busy.value = false }
}
</script>

<style scoped>
.loginwrap {
  position: fixed; inset: 0; width: 100%; height: 100%;
  display: flex; align-items: stretch;
  background: transparent; overflow: hidden; box-sizing: border-box;
  overscroll-behavior: none;
}
.hero-side {
  flex: 1 1 58%; position: relative; overflow: hidden;
  display: flex; align-items: center; justify-content: center;
  padding: 32px 60px; box-sizing: border-box;
}
.hero-grid {
  position: absolute; inset: 0; pointer-events: none;
  background-image:
    linear-gradient(rgba(52, 211, 153, .10) 1px, transparent 1px),
    linear-gradient(90deg, rgba(52, 211, 153, .10) 1px, transparent 1px);
  background-size: 46px 46px;
  -webkit-mask-image: radial-gradient(circle at 42% 46%, #000 0%, transparent 70%);
  mask-image: radial-gradient(circle at 42% 46%, #000 0%, transparent 70%);
  opacity: .55;
  animation: gridDrift 28s linear infinite;
}
@keyframes gridDrift { to { background-position: 46px 46px, 46px 46px; } }
.hero-rings {
  position: absolute; right: -9%; top: 50%; width: 580px; height: 580px;
  transform: translateY(-50%); pointer-events: none;
}
.hero-rings i {
  position: absolute; inset: 0; border-radius: 50%;
  border: 1px solid rgba(52, 211, 153, .20);
  animation: ringPulse 7s ease-in-out infinite;
}
.hero-rings i:nth-child(2) { inset: 13%; border-color: rgba(163, 230, 53, .16); animation-delay: 1.2s; }
.hero-rings i:nth-child(3) { inset: 27%; border-color: rgba(34, 211, 238, .14); animation-delay: 2.4s; }
@keyframes ringPulse {
  0%, 100% { transform: scale(.96); opacity: .35; }
  50% { transform: scale(1.03); opacity: .85; }
}
.hero-glow {
  position: absolute; width: 680px; height: 680px; right: -180px; top: -240px; border-radius: 50%;
  background: radial-gradient(circle, rgba(52, 211, 153, .20), transparent 66%);
  filter: blur(28px); pointer-events: none;
  animation: glowPulse 9s ease-in-out infinite;
}
.hero-glow::after {
  content: ''; position: absolute; left: -440px; top: 560px; width: 560px; height: 560px; border-radius: 50%;
  background: radial-gradient(circle, rgba(163, 230, 53, .13), transparent 66%);
}
.hero-inner { position: relative; z-index: 1; max-width: 560px; animation: fadeUp .55s var(--ease-out) both; }
.hero-brand {
  display: flex; align-items: center; gap: 9px; font-size: 13px; font-weight: 650;
  color: var(--ink-2); letter-spacing: -.01em;
}
.live-pill {
  display: inline-flex; align-items: center; gap: 5px; margin-left: 4px;
  padding: 2px 8px; border-radius: 99px; font-size: 9.5px; font-weight: 800; letter-spacing: .10em;
  color: var(--brand-ink); background: var(--brand-soft); border: 1px solid rgba(52, 211, 153, .22);
}
.live-pill i { width: 5px; height: 5px; border-radius: 50%; background: var(--brand); animation: pulseDot 2.4s ease infinite; }
.logo {
  width: 28px; height: 28px; border-radius: 9px; display: grid; place-items: center;
  background: var(--brand-grad); color: #04140d;
  box-shadow: 0 6px 18px -6px rgba(52, 211, 153, .85), inset 0 1px 0 rgba(255, 255, 255, .5);
}
.hero-title {
  font-size: 54px; line-height: 1.04; letter-spacing: -.045em; font-weight: 790;
  margin: 32px 0 16px;
  background: linear-gradient(165deg, var(--ink) 30%, color-mix(in srgb, var(--ink) 55%, var(--brand)) 100%);
  -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
}
.hero-sub { font-size: 16.5px; line-height: 1.55; color: var(--ink-2); margin: 0; letter-spacing: -.012em; max-width: 480px; }
.features { list-style: none; margin: 30px 0 0; padding: 0; display: flex; flex-direction: column; gap: 12px; }
.features li { display: flex; align-items: center; gap: 11px; font-size: 14px; color: var(--ink-2); }
.tick {
  width: 19px; height: 19px; border-radius: 50%; display: grid; place-items: center;
  background: var(--brand-grad); color: #04140d; flex-shrink: 0;
  box-shadow: 0 3px 10px -4px rgba(52, 211, 153, .8);
}
.hero-facts {
  display: flex; gap: 48px; margin-top: 46px; padding-top: 28px;
  border-top: 1px solid var(--line-soft);
}
.fact b {
  display: block; font-size: 30px; font-weight: 780; letter-spacing: -.035em;
  background: linear-gradient(180deg, var(--ink), var(--brand-ink));
  -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
}
.fact span { font-size: 12px; color: var(--ink-3); }

.form-side {
  position: relative;
  flex: 1 1 42%; display: flex; align-items: center; justify-content: center;
  padding: 32px 44px; box-sizing: border-box; overflow: hidden;
  background: linear-gradient(160deg, color-mix(in srgb, var(--surface) 72%, transparent), transparent 85%);
  border-left: 1px solid var(--line-soft);
}
.form-side::before {
  content: ''; position: absolute; width: 480px; height: 480px; border-radius: 50%;
  left: 50%; top: 50%; transform: translate(-50%, -50%); pointer-events: none;
  background: radial-gradient(circle, rgba(52, 211, 153, .10), transparent 68%);
  filter: blur(20px);
}
.form-card {
  position: relative; width: 404px; max-width: 100%;
  padding: 34px 32px 28px;
  border-radius: var(--r-xl);
  border: 1px solid var(--line);
  background: var(--surface);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  box-shadow: var(--shadow-lg), inset 0 1px 0 rgba(255, 255, 255, .4);
  animation: fadeUp .5s var(--ease-out) .06s both;
}
.form-card::before {
  content: ''; position: absolute; top: -1px; left: 28px; right: 28px; height: 1px; border-radius: 1px;
  background: linear-gradient(90deg, transparent, rgba(52, 211, 153, .8), rgba(163, 230, 53, .5), transparent);
}
.login-lang {
  display: inline-flex; align-items: center; gap: 2px; margin-bottom: 14px;
  padding: 2px 5px; border-radius: 99px; background: var(--fill-2); border: 1px solid var(--line-soft);
}
.langbtn {
  border: none; background: transparent; cursor: pointer; padding: 2px 7px; border-radius: 7px;
  color: var(--ink-3); font-size: 11.5px; font-weight: 700; font-family: inherit;
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
}
.langbtn:hover { background: var(--fill); color: var(--ink); }
.langbtn.on { background: var(--surface); color: var(--brand-ink); box-shadow: 0 1px 3px rgba(0, 0, 0, .14), 0 0 0 1px rgba(52, 211, 153, .16); }
.langsep { color: var(--ink-4); font-size: 10.5px; }
.fc-head { margin-bottom: 24px; }
.fc-head h2 { font-size: 29px; font-weight: 760; letter-spacing: -.035em; margin: 0; }
.fc-sub { font-size: 13.5px; color: var(--ink-2); margin: 7px 0 0; line-height: 1.55; }
.fc-aux { display: flex; justify-content: flex-end; margin: -6px 0 10px; }
.linkbtn {
  border: none; background: transparent; padding: 2px 4px; cursor: pointer;
  font-size: 12.5px; font-weight: 600; color: var(--brand-ink); font-family: inherit;
  transition: opacity var(--dur-fast) var(--ease);
}
.linkbtn:hover { opacity: .8; text-decoration: underline; }
.submit {
  position: relative; overflow: hidden;
  width: 100%; height: 48px; margin-top: 6px; border: none; border-radius: 14px; cursor: pointer;
  font-size: 15.5px; font-weight: 700; color: #04140d; font-family: inherit;
  background: var(--brand-grad);
  box-shadow: 0 12px 28px -12px rgba(52, 211, 153, .85), inset 0 1px 0 rgba(255, 255, 255, .45);
  transition: filter var(--dur-fast) var(--ease), transform var(--dur-fast) var(--ease-out), box-shadow var(--dur) var(--ease);
  display: grid; place-items: center;
}
.submit::after {
  content: ''; position: absolute; top: -60%; bottom: -60%; left: -40%; width: 36%;
  background: linear-gradient(100deg, transparent, rgba(255, 255, 255, .6), transparent);
  transform: translateX(-180%) skewX(-18deg);
}
.submit:hover:not(:disabled) { filter: brightness(1.07); transform: translateY(-1.5px); box-shadow: 0 16px 34px -12px rgba(52, 211, 153, .95); }
.submit:hover:not(:disabled)::after { animation: sheen .85s var(--ease-out); }
.submit:active:not(:disabled) { transform: translateY(0) scale(.985); filter: brightness(.97); }
.submit:disabled { opacity: .6; cursor: default; }
.spin {
  width: 17px; height: 17px; border-radius: 50%; border: 2px solid rgba(4, 20, 13, .3);
  border-top-color: #04140d; animation: spin .7s linear infinite;
}
.fc-foot { margin-top: 22px; font-size: 11.5px; color: var(--ink-3); line-height: 1.55; }

/* main.ts 已按 1440px 基准做全局等比例缩放，窄视口无需上下堆叠，保持双栏居中不溢出 */
</style>
