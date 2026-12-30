<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { workspaceLinks } from '@/config/navigation'
import { useWorkspace } from '@/stores/modules/workspace'
import { modules, entryFor } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
import FeatureFinder from './components/FeatureFinder.vue'
import LoginView from '@/views/login/index.vue'
import WorkspaceHeader from './components/WorkspaceHeader.vue'
import WorkspaceSidebar from './components/WorkspaceSidebar.vue'

defineOptions({ name: 'WorkspaceLayout' })

const store = useWorkspace()
const route = useRoute()
const router = useRouter()
const drafts = useDrafts()
const finder = ref(false)
const domain = ref('')
function findFeatures(module = '') {
  if (!store.authenticated) return
  domain.value = module
  finder.value = true
}
provide('findFeatures', findFeatures)
function keyboard(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && store.authenticated) {
    event.preventDefault()
    closeNavigation()
    findFeatures()
  }
}
onMounted(() => window.addEventListener('keydown', keyboard))
onBeforeUnmount(() => window.removeEventListener('keydown', keyboard))
const navigation = ref<HTMLDialogElement | null>(null)

const account = computed(() => route.path.startsWith('/workspace/account/'))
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
  if (!navigation.value?.open) return
  navigation.value.close()
  navigationOpener?.focus()
}

watch(() => route.fullPath, async () => {
  closeNavigation()
  finder.value = false
  if (route.name !== 'chat') drafts.handoff = undefined
  await nextTick()
  document.title = String(route.meta.title || '知识工作台') + ' · 知库助手'
  document.getElementById('main')?.focus()
})
watch(() => store.accessBlocked, blocked => { if (blocked) drafts.reset() }, { flush: 'sync' })
watch(() => store.authenticated, value => {
  if (!value) {
    closeNavigation()
    finder.value = false
    drafts.reset()
    void router.replace('/login')
  }
}, { flush: 'sync' })
</script>

<template>
  <RouterView v-if="!store.authenticated && route.meta.guestHelp" :key="route.path" />
  <LoginView v-else-if="!store.authenticated" />
  <div v-else class="app-layout">
    <WorkspaceSidebar v-if="!account" :links="links" />
    <div class="app-body" :class="{ 'account-body': account }">
      <WorkspaceHeader :links="links" @open-navigation="openNavigation" @find="findFeatures()" @logout="logout" />
      <main id="main" class="main-content" tabindex="-1"><RouterView :key="route.fullPath" /></main>
    </div>
    <FeatureFinder v-model="finder" :domain="domain" />
    <dialog ref="navigation" class="navigation-dialog" aria-label="主导航" @cancel.prevent="closeNavigation">
      <button @click="closeNavigation">关闭导航</button>
      <button @click="closeNavigation(); findFeatures()">全部功能</button>
      <nav><RouterLink v-for="link in links" :key="link.path" :to="link.path">{{ link.label }}</RouterLink></nav>
      <div class="module-drawer">
        <button v-for="item in modules" :key="item.domain" @click="closeNavigation(); router.push(entryFor(item.domain))">
          {{ item.moduleName }}
        </button>
      </div>
    </dialog>
  </div>
</template>
<style scoped>
.account-body{margin-left:0}
.module-drawer{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:18px}
.module-drawer button{font-size:14px;padding-inline:5px}
</style>
