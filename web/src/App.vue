<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useWorkspace } from './stores/workspace'
import { isUuid } from './api/contracts'
import LoginView from './views/LoginView.vue'
const store = useWorkspace()
const route = useRoute()
const router = useRouter()
const navigation = ref<HTMLDialogElement | null>(null)
const collapsed = ref(false)
const theme = ref('system')
let navigationOpener: HTMLElement | null = null
const links = computed(() => {
  const kb = route.params.kbId
  return [{ path: '/spaces', label: '知识库', icon: '▤' }, ...(isUuid(kb) ? [
    { path: `/spaces/${kb}`, label: '库详情', icon: '◇' },
    { path: `/spaces/${kb}/chat`, label: '问答', icon: '↗' },
    { path: `/spaces/${kb}/history`, label: '历史', icon: '◷' },
    { path: `/spaces/${kb}/settings`, label: '检索设置', icon: '☷' },
  ] : [])]
})
async function logout() { store.logout(); await router.replace('/login') }
function openNavigation() { navigationOpener = document.activeElement as HTMLElement; navigation.value?.showModal() }
function closeNavigation() { navigation.value?.close(); navigationOpener?.focus() }
watch(() => route.fullPath, async () => { closeNavigation(); await nextTick(); document.getElementById('main')?.focus() })
watch(() => store.authenticated, value => { if (!value) { closeNavigation(); void router.replace('/login') } }, { flush: 'sync' })
watch(theme, value => { document.documentElement.dataset.theme = value })
onMounted(() => { document.documentElement.dataset.theme = theme.value })
onBeforeUnmount(() => { delete document.documentElement.dataset.theme })
</script>
<template>
  <a class="skip-link" href="#main">跳至主要内容</a>
  <div class="theme-control"><label><span class="sr-only">颜色主题</span><select v-model="theme" aria-label="颜色主题"><option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option></select></label></div>
  <LoginView v-if="!store.authenticated" />
  <div v-else class="app-layout" :class="{ 'nav-collapsed': collapsed }">
    <aside class="sidebar">
      <RouterLink class="brand" to="/spaces" aria-label="知库 · 知识库列表"><span class="brand-mark">知</span><span>知库<small>知识工作台</small></span></RouterLink>
      <p class="nav-label">工作空间</p>
      <nav aria-label="主导航"><RouterLink v-for="link in links" :key="link.path" :to="link.path" :aria-label="link.label" :title="link.label" :class="{ selected: route.path === link.path }" :aria-current="route.path === link.path ? 'page' : undefined"><span class="nav-icon" aria-hidden="true">{{ link.icon }}</span><span class="nav-text">{{ link.label }}</span></RouterLink></nav>
      <button class="nav-toggle" :aria-expanded="!collapsed" aria-label="收起或展开导航" @click="collapsed = !collapsed">{{ collapsed ? '→' : '← 收起导航' }}</button>
      <div class="sidebar-foot">原文检索 · 来源可追溯<p>当前运行期的知识工作空间</p></div>
    </aside>
    <div class="app-body">
      <header class="topbar"><button class="mobile-menu" aria-label="打开导航" @click="openNavigation">☰</button><span class="muted small">知识库问答</span><div class="topbar-account"><span class="small">已认证</span><button class="text-button" @click="logout">退出</button></div></header>
      <main id="main" class="main-content" tabindex="-1"><RouterView :key="route.fullPath" /></main>
    </div>
    <dialog ref="navigation" class="navigation-dialog" aria-label="主导航" @cancel.prevent="closeNavigation"><button @click="closeNavigation">关闭导航</button><nav><RouterLink v-for="link in links" :key="link.path" :to="link.path">{{ link.label }}</RouterLink></nav></dialog>
  </div>
</template>
