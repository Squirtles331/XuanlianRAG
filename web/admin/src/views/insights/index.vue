<script setup lang="ts">
import { useAdmin } from '@/stores/admin'
import Analytics from './Analytics.vue'
import Clients from './Clients.vue'

defineOptions({ name: 'InsightPages' })
defineProps<{ page: 'analytics' | 'clients' }>()
const admin = useAdmin()
</script>

<template>
  <Analytics v-if="page === 'analytics' && admin.view.admin && admin.view.monitor" />
  <Clients v-else-if="page === 'clients' && admin.view.admin && admin.view.security && admin.view.clients"
    :policies="admin.view.clients" />
  <a-result v-else status="403" title="无权访问该页面" />
</template>
