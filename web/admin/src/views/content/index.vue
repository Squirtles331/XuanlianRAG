<script setup lang="ts">
import Files from './Files.vue'
import Notices from './Notices.vue'
import Inbox from './Inbox.vue'
import Profile from './Profile.vue'
import Storage from './Storage.vue'
import { useAdmin } from '@/stores/admin'

defineOptions({ name: 'ContentPages' })
defineProps<{ page: string }>()
const admin = useAdmin()
</script>

<template>
  <Files v-if="page === 'files'" />
  <Notices v-else-if="page === 'notices' && admin.view.admin" />
  <Inbox v-else-if="page === 'inbox'" />
  <Profile v-else-if="page === 'profile'" />
  <Storage v-else-if="page === 'storage' && admin.view.admin && admin.view.storage" />
  <a-result v-else status="403" title="无权访问该页面" />
</template>
