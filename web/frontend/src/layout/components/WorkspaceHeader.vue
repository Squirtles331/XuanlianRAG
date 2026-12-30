<script setup lang="ts">
import type { NavigationLink } from '@/config/navigation'
defineProps<{ links: NavigationLink[] }>()
const emit = defineEmits<{ openNavigation: []; logout: []; find: [] }>()
</script>

<template>
  <header class="topbar">
    <button class="mobile-menu" aria-label="打开导航" @click="emit('openNavigation')">☰</button>
    <img src="@/assets/v3/logo.svg" alt="" width="17" height="17">
    <strong>知库助手</strong>
    <nav aria-label="当前知识库"><RouterLink v-for="link in links" :key="link.path" :to="link.path">{{ link.label }}</RouterLink></nav>
    <button class="text-button feature-toggle" title="Ctrl + K" @click="emit('find')">全部功能</button>
    <span class="topbar-account">已认证</span><button class="text-button" @click="emit('logout')">退出</button>
  </header>
</template>
<style scoped>
.topbar .feature-toggle{margin-left:auto}
.topbar .topbar-account{margin-left:0}
@media(max-width:767px){.topbar .feature-toggle{display:none}}
</style>
