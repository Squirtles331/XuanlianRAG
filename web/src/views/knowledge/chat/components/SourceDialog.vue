<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { Segment } from '@/types/knowledge'
const props = defineProps<{ segment: Segment | null; index: number; kbName: string }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLElement | null>(null)
const desktop = ref(false)
let media: MediaQueryList | undefined
let opener: HTMLElement | null = null
const copied = ref('')
async function open() {
  opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
  copied.value = ''; await nextTick()
  if (dialog.value instanceof HTMLDialogElement) dialog.value.showModal()
  else dialog.value?.querySelector('button')?.focus()
}
function restoreFocus() { if (opener?.isConnected) opener.focus(); else document.getElementById('main')?.focus() }
function close() { if (dialog.value instanceof HTMLDialogElement) dialog.value.close(); emit('close'); restoreFocus() }
async function resize() {
  desktop.value = media?.matches ?? false
  await nextTick()
  if (props.segment) {
    if (dialog.value instanceof HTMLDialogElement && !dialog.value.open) dialog.value.showModal()
    dialog.value?.querySelector('button')?.focus()
  }
}
onMounted(() => { media = window.matchMedia('(min-width: 1200px)'); void resize(); media.addEventListener('change', resize) })
onBeforeUnmount(() => media?.removeEventListener('change', resize))
watch(() => props.segment, (value, previous) => {
  if (!value && previous) {
    if (dialog.value instanceof HTMLDialogElement && dialog.value.open) dialog.value.close()
    restoreFocus()
  }
})
async function copy(value: string) {
  try { await navigator.clipboard.writeText(value); copied.value = '来源标识已复制' }
  catch { copied.value = '复制不可用，请手动选择来源标识' }
}
defineExpose({ open })
</script>
<template>
  <component :is="desktop ? 'aside' : 'dialog'" v-if="!desktop || segment" id="source-dialog" ref="dialog" :class="desktop ? 'source-panel panel' : 'source-dialog'" aria-labelledby="source-title" @cancel.prevent="close" @keydown.esc.prevent="close">
    <header class="section-heading"><h2 id="source-title">片段 {{ index + 1 }} 的来源</h2><button @click="close">返回问答</button></header>
    <template v-if="segment">
      <p class="badge info">抽取式 · 非模型生成</p>
      <dl class="source-fields">
        <dt>所属知识库</dt><dd>{{ kbName }}</dd>
        <dt>文档标识</dt><dd><code>{{ segment.source.documentId }}</code> <button class="text-button" @click="copy(segment.source.documentId)">复制文档标识</button></dd>
        <dt>文档版本</dt><dd>{{ segment.source.documentVersion }}</dd>
        <dt>片段标识</dt><dd><code>{{ segment.source.chunkId }}</code></dd>
        <dt>原文定位</dt><dd>{{ segment.source.locator }}</dd>
      </dl>
      <h3>片段原文</h3><p class="source-text">{{ segment.text }}</p>
      <p role="status">{{ copied }}</p>
    </template>
  </component>
</template>
