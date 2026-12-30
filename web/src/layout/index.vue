<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { workspaceLinks } from '@/config/navigation'
import { useWorkspace } from '@/stores/modules/workspace'
import LoginView from '@/views/login/index.vue'
import WorkspaceHeader from './components/WorkspaceHeader.vue'
import WorkspaceSidebar from './components/WorkspaceSidebar.vue'

defineOptions({ name: 'WorkspaceLayout' })

const store = useWorkspace()
const route = useRoute()
const router = useRouter()
const navigation = ref<HTMLDialogElement | null>(null)
const collapsed = ref(false)
const links = computed(() => workspaceLinks(route.params.kbId))
let navigationOpener: HTMLElement | null = null

async function logout() {
  store.logout()
  await router.replace('/login')
}

function openNavigation() {
  navigationOpener = document.activeElement as HTMLElement
  navigation.value?.showModal()
}

function closeNavigation() {
  navigation.value?.close()
  navigationOpener?.focus()
}

watch(() => route.fullPath, async () => {
  closeNavigation()
  await nextTick()
  document.getElementById('main')?.focus()
})
watch(() => store.authenticated, value => {
  if (!value) {
    closeNavigation()
    void router.replace('/login')
  }
}, { flush: 'sync' })
</script>

<template>
  <LoginView v-if="!store.authenticated" />
  <div v-else class="app-layout" :class="{ 'nav-collapsed': collapsed }">
    <WorkspaceSidebar :links="links" :collapsed="collapsed" @toggle="collapsed = !collapsed" />
    <div class="app-body">
      <WorkspaceHeader @open-navigation="openNavigation" @logout="logout" />
      <main id="main" class="main-content" tabindex="-1"><RouterView :key="route.fullPath" /></main>
    </div>
    <dialog ref="navigation" class="navigation-dialog" aria-label="主导航" @cancel.prevent="closeNavigation">
      <button @click="closeNavigation">关闭导航</button>
      <nav><RouterLink v-for="link in links" :key="link.path" :to="link.path">{{ link.label }}</RouterLink></nav>
    </dialog>
  </div>
</template>
