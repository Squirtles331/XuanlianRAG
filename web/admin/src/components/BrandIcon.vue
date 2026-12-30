<script setup lang="ts">
defineProps<{ logo?: string }>()
</script>
<template>
  <svg viewBox="0 0 40 40" class="brand-icon" aria-hidden="true">
    <rect x="1" y="1" width="38" height="38" rx="11" fill="currentColor"/>
    <g fill="white">
      <path v-if="logo === 'book'" d="M7 10Q14 9 19 13V32Q14 28 7 29ZM33 10Q26 9 21 13V32Q26 28 33 29Z"/>
      <path v-else-if="logo === 'cube'" d="M20 6 33 13 20 20 7 13ZM7 16 18.5 22V34L7 28ZM33 16 21.5 22V34L33 28Z"/>
      <path v-else d="M6 14 20 6 34 14 20 22ZM6 21 10 19 20 25 30 19 34 21 20 29ZM6 27 10 25 20 31 30 25 34 27 20 35Z"/>
    </g>
  </svg>
</template>
<style scoped>
.brand-icon{width:34px;height:34px;color:rgb(var(--primary-6));flex:none}
</style>
