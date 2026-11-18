<template>
  <div class="loginwrap">
    <el-card class="logincard">
      <div class="logo"><el-icon :size="20"><CircleCheckFilled /></el-icon></div>
      <h2>智能测试平台</h2>
      <p class="dim" v-if="setupMode">系统还没有账号，先创建 Owner 账号（之后可在页面里给成员建号）。</p>
      <p class="dim" v-else>登录后继续使用平台。</p>
      <el-form label-position="top" @submit.prevent>
        <el-form-item label="用户名">
          <el-input v-model="username" placeholder="如 steven" @keyup.enter="submit" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="password" type="password" show-password placeholder="至少 6 位" @keyup.enter="submit" />
        </el-form-item>
        <el-button type="primary" class="full" :loading="busy" @click="submit">
          {{ setupMode ? '创建 Owner 并登录' : '登录' }}
        </el-button>
        <div v-if="err" class="err" style="margin-top:10px">{{ err }}</div>
      </el-form>
    </el-card>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api, saveSession } from '../api'
const router = useRouter()
const username = ref(''); const password = ref('')
const setupMode = ref(false); const busy = ref(false); const err = ref('')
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
.loginwrap { min-height: 100vh; display: flex; align-items: center; justify-content: center; background: #f8f9fa; }
.logincard { width: 380px; border-radius: 16px; padding: 10px 8px; }
.logo { width: 40px; height: 40px; border-radius: 10px; background: #1a73e8; color: #fff; display: flex; align-items: center; justify-content: center; }
h2 { margin: 14px 0 4px; font-size: 20px; }
.full { width: 100%; }
.dim { color: #80868b; font-size: 13px; }
.err { color: #d93025; font-size: 13px; }
</style>
