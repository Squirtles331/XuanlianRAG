<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useWorkspace } from '@/stores/modules/workspace'
import BrandPanel from '@/components/BrandPanel.vue'
import ErrorPanel from '@/components/ErrorPanel/index.vue'

defineOptions({ name: 'LoginView' })

const store = useWorkspace()
const router = useRouter()
const credential = ref('')
const submitting = ref(false)
const loginError = computed(() => store.authError ?? store.errors.auth)
watch(() => store.authError, () => { credential.value = '' })
onBeforeUnmount(() => { credential.value = '' })
async function login() {
  if (submitting.value) return
  submitting.value = true
  const task = store.login(credential.value)
  credential.value = ''
  try { if (await task) await router.replace('/spaces') }
  finally { submitting.value = false }
}
</script>
<template>
  <div class="login-layout">
    <BrandPanel />
    <main id="main" class="login-card" tabindex="-1">
      <p class="login-kicker">本地工作空间</p>
      <h1>进入知识工作台</h1><p class="muted">浏览授权知识库，提出问题，核对每段回答的来源。</p>
      <form :aria-busy="submitting" @submit.prevent="login">
        <label for="credential">本次运行的开发凭据</label>
        <input id="credential" v-model="credential" type="password" autocomplete="off" spellcheck="false" :disabled="submitting" required aria-describedby="credential-help" />
        <p id="credential-help" class="small muted">由开发操作者提供。仅在内存中使用，刷新或退出后需重新输入。</p>
        <ErrorPanel v-if="loginError" :error="loginError" />
        <button class="primary login-submit" :disabled="submitting">{{ submitting ? '正在验证…' : '登录' }}</button>
      </form>
      <div class="login-help"><RouterLink to="/login/invite">邀请注册</RouterLink><RouterLink to="/login/recover">找回密码</RouterLink><RouterLink to="/login/challenge">登录验证</RouterLink></div>
      <div class="login-boundary"><strong>原文检索 · 来源可核查</strong><p>会话与设置保留在当前服务运行期，服务重启后清空。</p></div>
    </main>
  </div>
</template>
