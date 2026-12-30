<script setup lang="ts">
import { computed } from 'vue'
import { useAdmin } from '@/stores/admin'
import Registry from './Registry.vue'
import DictionaryView from './DictionaryView.vue'
import type { Directory } from './model'

defineOptions({ name: 'OrganizationView' })
const props = defineProps<{ page: string }>()
const admin = useAdmin()
const source = computed(() => admin.view as typeof admin.view & Directory)
const section = computed(() => {
  switch (props.page) {
    case 'users':
    case 'roles':
    case 'departments':
    case 'menus': return props.page
    default: return null
  }
})
</script>

<template>
  <DictionaryView v-if="page === 'dictionaries'" :dictionaries="source.dictionaries" />
  <Registry v-else-if="section" :key="section" :section="section" :source="source" />
</template>
