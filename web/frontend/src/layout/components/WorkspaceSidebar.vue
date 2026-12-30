<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ProductNav from '@/components/ProductNav.vue'
import { entryFor, pageAt } from '@/config/workbench'
import type { NavigationLink } from '@/config/navigation'

const props = defineProps<{ links: NavigationLink[] }>()
const route = useRoute()
const router = useRouter()
const current = computed(() => pageAt.get(route.path)?.domain ??
  (['chat','settings','history'].includes(String(route.name)) ? 'B02' : 'B04'))

function open(id: string) {
  if (id === 'new' || id === 'B02') {
    const chat = props.links.find(item => item.path.endsWith('/chat'))
    return router.push(chat?.path ?? entryFor('B02'))
  }
  return router.push(entryFor(id === 'profile' ? 'A01' : id))
}
</script>
<template>
  <aside class="sidebar">
    <ProductNav :current="current" account="个人中心" @open="open" />
  </aside>
</template>
