<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useWorkspace } from './stores/workspace'
import ErrorPanel from './components/ErrorPanel.vue'
const store = useWorkspace()
const route = useRoute()
const router = useRouter()
const credential = ref('')
const navigation = ref<HTMLDialogElement | null>(null)
let navigationOpener: HTMLElement | null = null
const submitting = ref(false)
const loginError = computed(() => store.authError ?? store.errors.auth)
async function login() {
  if (submitting.value) return
  submitting.value = true
  const task = store.login(credential.value)
  credential.value = ''
  try { if (await task) await router.replace('/knowledge') }
  finally { submitting.value = false }
}
async function logout() { store.logout(); credential.value = ''; await router.replace('/knowledge') }
function openNavigation() { navigationOpener = document.activeElement as HTMLElement; navigation.value?.showModal() }
function closeNavigation() { navigation.value?.close(); navigationOpener?.focus() }
watch(() => route.fullPath, closeNavigation)
</script>
<template>
  <a class="skip-link" href="#main">跳至主要内容</a>
  <div v-if="!store.authenticated" class="login-layout">
    <div class="login-brand"><span class="brand-mark">知</span><span>知库 / KNOWLEDGE WORKSPACE</span></div>
    <main id="main" class="login-card" tabindex="-1">
      <span class="badge warning">本地开发</span><p class="eyebrow">从可信资料开始</p>
      <h1>进入知识工作台</h1><p class="muted">查看授权知识库，按原文检索，逐段追溯来源。</p>
      <form @submit.prevent="login">
        <label for="credential">本次运行的开发凭据</label>
        <input id="credential" v-model="credential" type="password" autocomplete="off" spellcheck="false" :disabled="submitting" required aria-describedby="credential-help" />
        <p id="credential-help" class="small muted">由开发操作者提供。仅在内存中使用，刷新或退出后需重新输入。</p>
        <ErrorPanel v-if="loginError" :error="loginError" />
        <button class="primary login-submit" :disabled="submitting">{{ submitting ? '正在验证…' : '验证并进入 →' }}</button>
      </form>
      <div class="login-boundary"><strong>抽取式检索 · 非模型生成</strong><p>仅使用本地授权样例。服务重启将清除本轮会话和设置。</p></div>
    </main>
    <p class="login-footer">每个片段，都有可核查的来源。</p>
  </div>
  <div v-else class="app-layout">
    <aside class="sidebar">
      <RouterLink class="brand" to="/knowledge"><span class="brand-mark">知</span><span>知库<small>知识工作台</small></span></RouterLink>
      <p class="nav-label">工作空间</p>
      <nav aria-label="主导航"><RouterLink to="/knowledge" :class="{ selected: route.path.startsWith('/knowledge') }">▤ <span>知识库</span></RouterLink><RouterLink to="/settings" :class="{ selected: route.path.startsWith('/settings') }">☷ <span>检索设置</span></RouterLink></nav>
      <div class="sidebar-foot"><span class="status-dot"></span> 本地开发切片<p>原文检索 · 来源可追溯</p></div>
    </aside>
    <div class="app-body">
      <header class="topbar"><button class="mobile-menu" aria-label="打开导航" @click="openNavigation">☰</button><span class="muted small">知识库问答</span><div class="topbar-account"><span class="badge warning">本地开发</span><span class="small">已认证</span><button class="text-button" @click="logout">退出</button></div></header>
      <main id="main" class="main-content" tabindex="-1"><RouterView :key="route.fullPath" /></main>
    </div>
    <dialog ref="navigation" class="navigation-dialog" aria-label="主导航" @cancel.prevent="closeNavigation"><button @click="closeNavigation">关闭导航</button><nav><RouterLink to="/knowledge">知识库</RouterLink><RouterLink to="/settings">检索设置</RouterLink></nav></dialog>
  </div>
</template>
