<script setup lang="ts">
import { useRoute } from 'vue-router'
import type { NavigationLink } from '@/config/navigation'

defineProps<{ links: NavigationLink[]; collapsed: boolean }>()
const emit = defineEmits<{ toggle: [] }>()
const route = useRoute()
</script>

<template>
  <aside class="sidebar">
    <RouterLink class="brand" to="/spaces" aria-label="知库 · 知识库列表"><span class="brand-mark">知</span><span>知库<small>知识工作台</small></span></RouterLink>
    <p class="nav-label">工作空间</p>
    <nav aria-label="主导航">
      <RouterLink
        v-for="link in links" :key="link.path" :to="link.path"
        :aria-label="link.label" :title="link.label" :class="{ selected: route.path === link.path }"
        :aria-current="route.path === link.path ? 'page' : undefined"
      ><span class="nav-icon" aria-hidden="true">{{ link.icon }}</span><span class="nav-text">{{ link.label }}</span></RouterLink>
    </nav>
    <button class="nav-toggle" :aria-expanded="!collapsed" aria-label="收起或展开导航" @click="emit('toggle')">{{ collapsed ? '→' : '← 收起导航' }}</button>
    <div class="sidebar-foot">原文检索 · 来源可追溯<p>当前运行期的知识工作空间</p></div>
  </aside>
</template>
