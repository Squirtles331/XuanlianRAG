<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { decodeFile } from './model'

const props = defineProps<{ content: string; type: 'wav' | 'mp4' }>()
const player = ref<HTMLMediaElement>()
const failed = ref(false)
const url = URL.createObjectURL(new Blob([decodeFile(props.content)], {
  type: props.type === 'mp4' ? 'video/mp4' : 'audio/wav',
}))
onBeforeUnmount(() => {
  player.value?.pause()
  player.value?.removeAttribute('src')
  player.value?.load()
  URL.revokeObjectURL(url)
})
</script>

<template>
  <a-alert v-if="failed" type="warning">浏览器无法解码此媒体，请下载原件。</a-alert>
  <video v-else-if="type === 'mp4'" ref="player" :src="url" preload="metadata" controls @error="failed = true" />
  <audio v-else ref="player" :src="url" preload="metadata" controls @error="failed = true" />
</template>

<style scoped>
audio, video { width: 100%; max-height: 55vh; }
</style>
