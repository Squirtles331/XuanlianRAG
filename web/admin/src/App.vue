<script setup lang="ts">
import { watch } from 'vue'
import { useRouter } from 'vue-router'
import { Message, Modal } from '@arco-design/web-vue'
import { useAdmin } from './stores/admin'
import WorkspaceLayout from './layout/WorkspaceLayout.vue'
import { visiblePages } from './router/pages'

const admin = useAdmin()
const router = useRouter()
watch(() => admin.loggedIn, loggedIn => {
  if (!loggedIn) {
    Modal.destroyAll()
    Message.clear()
    document.title = '玄链知库 · 管理后台'
    void router.replace('/login')
  }
})
watch(() => admin.view, view => {
  if (!view) return
  const active = router.currentRoute.value.name
  if (active && active !== 'login' && !visiblePages(view).some(([key]) => key === active)) {
    void router.replace('/home')
  }
})
</script>
<template>
  <WorkspaceLayout v-if="admin.loggedIn && $route.name !== 'login'" />
  <RouterView v-else-if="$route.name === 'login'" />
</template>
