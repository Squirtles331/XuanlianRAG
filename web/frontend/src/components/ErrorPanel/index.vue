<script setup lang="ts">
import { ref } from 'vue'
import type { ApiError } from '@/utils/http'

defineOptions({ name: 'ErrorPanel' })

defineProps<{ error: ApiError }>()
const copied = ref('')
async function copy(value: string) {
  try { await navigator.clipboard.writeText(value); copied.value = '追踪 ID 已复制' }
  catch { copied.value = '复制不可用，请选中追踪 ID 手动复制' }
}
</script>
<template>
  <div class="error-panel" role="alert">
    <strong>{{ error.message }}</strong>
    <p v-if="error.traceId" class="trace">追踪 ID：<code>{{ error.traceId }}</code> <button class="text-button" @click="copy(error.traceId)">复制追踪 ID</button></p>
    <p v-if="error.retryAt">最早可重试时间：{{ new Date(error.retryAt).toLocaleTimeString('zh-CN') }}</p>
    <span role="status">{{ copied }}</span>
    <slot />
  </div>
</template>
