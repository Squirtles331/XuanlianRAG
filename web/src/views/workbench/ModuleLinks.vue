<script setup lang="ts">
import { computed, inject } from 'vue'
import { entryFor, moduleAt, type ProductPage } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const findFeatures = inject<(domain?: string) => void>('findFeatures')!
const siblings = computed(() => {
  const pages = moduleAt.get(props.page.domain)!.pages.filter(p => p.kind !== 'guest' && p.kind !== 'login')
  const index = pages.indexOf(props.page)
  return pages.filter((p,i) => p !== props.page &&
    (p.path === entryFor(props.page.domain) || (i >= index-1 && i <= index+3) || !!drafts.entries[p.path]))
    .slice(0,5)
})
</script>
<template>
  <div class="module-links">
    <div class="bench-between">
      <h3>相关功能</h3>
      <button type="button" class="text-button" @click="findFeatures(page.domain)">查看全部</button>
    </div>
    <div class="bench-lines">
      <RouterLink v-for="item in siblings" :key="item.path" :to="item.path">
        <span>{{ item.title }}</span><small>{{ drafts.entries[item.path] ? '有草稿' : '›' }}</small>
      </RouterLink>
    </div>
  </div>
</template>
