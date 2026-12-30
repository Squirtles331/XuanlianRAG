<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import type { Preview } from './fileTools'
import { decodeFile } from './model'
import PdfPreview from './PdfPreview.vue'

const props = defineProps<{ data: Preview }>()
const { content, preview } = props.data
const failed = ref(false)
const player = ref<HTMLMediaElement>()
const text = preview === 'office' ? props.data.officeText
  : preview === 'text' ? new TextDecoder().decode(decodeFile(content)) : ''

// 不把下载文件作为活动文档嵌入页面。媒体只接受服务端确认过的两类自包含字节。
const src = preview === 'mp4' || preview === 'wav'
  ? URL.createObjectURL(new Blob([decodeFile(content)], { type: preview === 'mp4' ? 'video/mp4' : 'audio/wav' })) : ''
onBeforeUnmount(() => {
  player.value?.pause()
  if (src) URL.revokeObjectURL(src)
})
</script>

<template>
  <strong>{{ data.name }}</strong>
  <span v-if="preview === 'office'" class="muted">仅展示可读取的正文和已保存的单元格值，完整排版请以原件为准。</span>
  <pre v-if="preview === 'office' || preview === 'text'">{{ text }}</pre>
  <img v-else-if="preview === 'png' || preview === 'jpeg'" :alt="data.name" :src="'data:image/' + preview + ';base64,' + content" />
  <PdfPreview v-else-if="preview === 'pdf'" :content="content" />
  <a-alert v-else-if="failed" type="warning">浏览器不能播放此文件，请下载后查看。</a-alert>
  <audio v-else-if="preview === 'wav'" ref="player" :src="src" controls preload="metadata" @error="failed = true" />
  <video v-else-if="preview === 'mp4'" ref="player" :src="src" controls preload="metadata" @error="failed = true" />
  <a-alert v-else>此文件仅支持下载。可预览纯文本、图片、PDF、DOCX、XLSX、PPTX 正文、PCM WAV 和自包含 MP4。</a-alert>
</template>

<style scoped>
pre { max-height: 50vh; overflow: auto; white-space: pre-wrap; line-height: 1.6; font: inherit; }
img, video, audio { display: block; max-width: 100%; max-height: 55vh; object-fit: contain; }
audio { width: 100%; }
</style>
