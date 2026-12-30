<script setup lang="ts">
import { useAdmin } from '@/stores/admin'
import ApplicationsPage from './ApplicationsPage.vue'
import TaskCenter from './TaskCenter.vue'
import CodeGenerator from './CodeGenerator.vue'

defineOptions({ name: 'DevelopmentHub' })
defineProps<{ page: string }>()
const admin = useAdmin()
</script>

<template>
  <section v-if="admin.view.admin" class="panel dev-hub">
    <ApplicationsPage v-if="page === 'applications'" />
    <TaskCenter v-else-if="page === 'tasks' || page === 'taskLogs'" :key="page" :logs-mode="page === 'taskLogs'" />
    <CodeGenerator v-else-if="page === 'generator'" />
  </section>
  <a-result v-else status="403" title="仅管理员可使用开发与调度功能" />
</template>

<style scoped>
.dev-hub { min-width: 0; }
.dev-hub :deep(.dev-filter) { margin-bottom: 18px; }
.dev-hub :deep(.dev-filter .arco-input-wrapper) { width: 260px; max-width: 100%; }
.dev-hub :deep(.dev-filter .arco-select) { width: 144px; }
.dev-hub :deep(.dev-meta) { margin-top: 4px; font-size: 12px; color: var(--color-text-3); }
.dev-hub :deep(.dev-actions) { display: flex; align-items: center; gap: 10px; }
.dev-hub :deep(.dev-actions .arco-link) { padding: 0; }
@media (max-width: 640px) {
  .dev-hub :deep(.dev-filter .arco-input-wrapper) { width: 100%; }
  .dev-hub :deep(.dev-filter .arco-select) { width: calc(50% - 5px); }
}
</style>
