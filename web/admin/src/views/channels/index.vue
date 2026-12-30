<script setup lang="ts">
defineOptions({ name: 'ChannelHub' })

import { useAdmin } from '@/stores/admin'
import Configurations from './Configurations.vue'
import SmsLogs from './SmsLogs.vue'
import type { Kind } from './model'

defineProps<{ page: Kind | 'smsLogs' }>()
const admin = useAdmin()
</script>

<template>
  <section v-if="admin.view.admin" class="panel channel-page">
    <SmsLogs v-if="page === 'smsLogs' && admin.view.smsLogs && admin.view.channels?.sms" />
    <Configurations v-else-if="page !== 'smsLogs' && admin.view.channels?.[page]" :key="page" :kind="page" />
    <a-result v-else status="403" title="当前空间未开放此功能" />
  </section>
  <a-result v-else status="403" title="仅管理员可管理消息渠道" />
</template>

<style scoped>
.channel-page { min-width: 0; display: flex; flex-direction: column; gap: 18px; }
.channel-page :deep(.channel-meta) { margin-top: 4px; font-size: 12px; color: var(--color-text-3); overflow-wrap: anywhere; }
.channel-page :deep(.channel-actions) { display: flex; gap: 10px; align-items: center; }
.channel-page :deep(.channel-actions .arco-link) { padding: 0; }
</style>
