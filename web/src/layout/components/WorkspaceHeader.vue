<script setup lang="ts">
import type { NavigationLink } from '@/config/navigation'
defineProps<{ links: NavigationLink[] }>()
const emit = defineEmits<{ openNavigation: []; logout: [] }>()
</script>

<template>
  <header class="topbar">
    <button class="mobile-menu" aria-label="打开导航" @click="emit('openNavigation')">☰</button>
    <img src="@/assets/v3/logo.svg" alt="" width="17" height="17">
    <strong>知库助手</strong>
    <nav aria-label="当前知识库"><RouterLink v-for="link in links" :key="link.path" :to="link.path">{{ link.label }}</RouterLink></nav>
    <span class="topbar-account">已认证</span><button class="text-button" @click="emit('logout')">退出</button>
  </header>
</template>
