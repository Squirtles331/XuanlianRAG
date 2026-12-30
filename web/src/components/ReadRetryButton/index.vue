<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useWorkspace } from '@/stores/modules/workspace'
import type { ReadChannel } from '@/stores/modules/workspace'

defineOptions({ name: 'ReadRetryButton' })

const props = defineProps<{ channel: ReadChannel }>()
const emit = defineEmits<{ retried: [success: boolean] }>()
const store = useWorkspace()
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => { timer = setInterval(() => { now.value = Date.now() }, 1000) })
onBeforeUnmount(() => clearInterval(timer))
async function retry() {
  const started = store.epoch
  const success = await store.retryRead(props.channel)
  if (started === store.epoch) emit('retried', success)
}
</script>
<template>
  <button type="button" :data-retry-channel="channel" :disabled="!store.canRetryRead(channel, now)" @click="retry">重试一次</button>
</template>
