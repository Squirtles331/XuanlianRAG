<script setup lang="ts">
const emit = defineEmits<{ openNavigation: []; logout: [] }>()
</script>

<template>
  <header class="topbar">
    <button class="mobile-menu" aria-label="打开导航" @click="emit('openNavigation')">☰</button>
    <span class="muted small">知识库问答</span>
    <div class="topbar-account"><span class="small">已认证</span><button class="text-button" @click="emit('logout')">退出</button></div>
  </header>
</template>
