<script setup lang="ts">

defineOptions({ name: 'LoadingState' })

withDefaults(defineProps<{ label?: string; rows?: number }>(), { label: '正在读取…', rows: 4 })
</script>
<template>
  <div class="loading-state" role="status" aria-busy="true">
    <span>{{ label }}</span>
    <div v-for="row in rows" :key="row" class="skeleton" aria-hidden="true"></div>
  </div>
</template>
