<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { Segment } from '@/types/knowledge'

const props = defineProps<{ segments: Segment[]; index: number; kbName: string }>()
const emit = defineEmits<{ close: []; select: [index: number] }>()
const dialog = ref<HTMLElement | null>(null)
const desktop = ref(false)
const comparing = ref(false)
const other = ref(0)
const copied = ref('')
const current = computed(() => props.segments[props.index])
const visible = computed(() => {
  if (!current.value) return []
  const entries = [{ index: props.index, segment: current.value }]
  if (comparing.value && props.segments[other.value] && other.value !== props.index) {
    entries.push({ index: other.value, segment: props.segments[other.value] })
  }
  return entries
})
let media: MediaQueryList | undefined
let opener: HTMLElement | null = null

function focusPanel() {
  if (dialog.value instanceof HTMLDialogElement && !dialog.value.open) dialog.value.showModal()
  dialog.value?.querySelector?.('button')?.focus()
}
async function open() {
  opener = document.activeElement as HTMLElement | null
  await nextTick()
  if (current.value) focusPanel()
}
function restoreFocus() {
  if (!opener) return
  if (opener.isConnected) opener.focus()
  else document.getElementById('main')?.focus()
  opener = null
}
function close() {
  if (dialog.value instanceof HTMLDialogElement && dialog.value.open) dialog.value.close()
  emit('close')
  restoreFocus()
}
async function resize() {
  desktop.value = media?.matches ?? false
  await nextTick()
  if (current.value) focusPanel()
}
onMounted(() => {
  media = window.matchMedia('(min-width: 1200px)')
  void resize()
  media.addEventListener('change', resize)
})
onBeforeUnmount(() => media?.removeEventListener('change', resize))

// 比较仅保留当前回答内的下标。刷新、换页或撤权时随授权段数组一起失效。
watch(() => props.segments, () => {
  comparing.value = false
  copied.value = ''
})
watch(current, (value, previous) => {
  copied.value = ''
  if (!value && previous) restoreFocus()
  if (other.value === props.index) other.value = props.index === 0 ? 1 : 0
})
function toggleCompare() {
  if (!comparing.value) other.value = props.index === 0 ? 1 : 0
  comparing.value = !comparing.value
}
async function copy(value: string) {
  try { await navigator.clipboard.writeText(value); copied.value = '来源标识已复制' }
  catch { copied.value = '复制不可用，请手动选择来源标识' }
}
defineExpose({ open })
</script>

<template>
  <component
    :is="desktop ? 'aside' : 'dialog'" v-if="current" id="source-dialog" ref="dialog"
    :class="desktop ? 'source-panel' : 'source-dialog'" aria-labelledby="source-title"
    @cancel.prevent="close" @keydown.esc.prevent="close"
  >
    <header class="source-heading">
      <h2 id="source-title" aria-live="polite">核对原文　{{ index + 1 }} / {{ segments.length }}</h2>
      <button class="text-button" aria-label="返回问答" @click="close">×</button>
    </header>
    <div class="source-pages" :class="{ comparing }">
      <article v-for="entry in visible" :key="entry.index" class="source-paper">
        <h3>文档 {{ entry.segment.source.documentId.slice(-8) }}　v{{ entry.segment.source.documentVersion }}</h3>
        <p class="source-locator">{{ entry.segment.source.locator }}</p>
        <h4>片段 {{ entry.index + 1 }} 原文</h4>
        <p class="source-text">{{ entry.segment.text }}</p>
        <dl class="source-fields">
          <dt>所属知识库</dt><dd>{{ kbName }}</dd>
          <dt>文档标识</dt><dd><code>{{ entry.segment.source.documentId }}</code></dd>
          <dt>片段标识</dt><dd><code>{{ entry.segment.source.chunkId }}</code></dd>
        </dl>
        <button class="text-button" @click="copy(entry.segment.source.documentId)">复制文档标识</button>
        <p class="source-hint">仅显示当前有权阅读的片段</p>
      </article>
    </div>
    <p v-if="copied" role="status">{{ copied }}</p>
    <div class="source-stepper">
      <button :disabled="index === 0" @click="emit('select', index - 1)">上一条</button>
      <button :disabled="index + 1 >= segments.length" @click="emit('select', index + 1)">下一条</button>
    </div>
    <label v-if="comparing && segments.length > 2" class="source-chooser">
      对比片段
      <select v-model="other">
        <option v-for="(_, position) in segments" :key="position" :value="position" :disabled="position === index">片段 {{ position + 1 }}</option>
      </select>
    </label>
    <button v-if="segments.length > 1" class="primary source-compare" :aria-pressed="comparing" @click="toggleCompare">
      {{ comparing ? '结束对比' : '对比两份依据' }}
    </button>
  </component>
</template>
