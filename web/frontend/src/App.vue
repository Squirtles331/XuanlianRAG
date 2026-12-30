<script setup lang="ts">
import { provide } from 'vue'
import { useTheme } from '@/hooks/useTheme'
import WorkspaceLayout from '@/layout/index.vue'

const theme = useTheme()
provide('workspaceTheme', theme)
</script>

<template>
  <a class="skip-link" href="#main">跳至主要内容</a>
  <div class="theme-control"><label><span class="sr-only">颜色主题</span><select v-model="theme" aria-label="颜色主题"><option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option></select></label></div>
  <WorkspaceLayout />
</template>
