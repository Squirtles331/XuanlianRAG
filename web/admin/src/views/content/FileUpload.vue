<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { Message } from '@arco-design/web-vue'
import { useAdmin } from '@/stores/admin'
import { formatSize, encodeFile, uploadError, type FileView } from './model'
import { directLimit, fileDigest, missingParts, type UploadProgress } from './fileTools'

const props = defineProps<{ files: FileView; parentId: string }>()
const emit = defineEmits<{ close: [] }>()
const admin = useAdmin()
const file = shallowRef<File>()
const info = shallowRef<UploadProgress>()
const error = ref('')
const sending = ref(false)
const intent = ref<'cancel' | 'pause' | ''>('')
const completing = ref(false)
const path = computed(() => '/uploads/' + info.value?.id)
const remaining = computed(() => Math.max(0, props.files.quotaBytes - props.files.usedBytes))
const blocked = computed(() => admin.busy || admin.stale)
let closed = false
onBeforeUnmount(() => { closed = true })
function pick(event: Event) {
  file.value = (event.target as HTMLInputElement).files?.[0]
  error.value = file.value ? uploadError(file.value, props.files) : ''
}

async function cancel() {
  intent.value = 'cancel'
  if (sending.value) return
  await discard()
}
async function discard() {
  const result = await admin.upload<{ cancelled: boolean }>(path.value, 'DELETE')
  if (closed) return
  if (result?.cancelled) {
    Message.success('已取消上传并清除暂存')
    emit('close')
  } else {
    error.value = '未能确认取消，请核对进度。'
    intent.value = ''
  }
}
async function send() {
  const input = file.value
  if (sending.value || blocked.value) return false
  error.value = input ? uploadError(input, props.files) : '请选择文件'
  if (!input || error.value) return false
  sending.value = true
  intent.value = ''
  try {
    const data = await input.arrayBuffer()
    if (closed || blocked.value) return false
    const bytes = new Uint8Array(data)
    const metadata = { name: input.name, parentId: props.parentId }
    if (input.size <= directLimit) {
      return await admin.write('/files', 'POST', { ...metadata, folder: false, content: encodeFile(bytes) }, '文件已上传')
    }
    // 暂停后以服务端确认的分片为准。同一会话重选原件时，服务端按目录、名称、大小及摘要恢复。
    const sha256 = info.value ? '' : await fileDigest(data)
    if (closed || blocked.value) return false
    const progress = info.value
      ? await admin.read<UploadProgress>(path.value)
      : await admin.upload<UploadProgress>('/uploads', 'POST', { ...metadata, size: input.size, sha256 })
    if (closed || !progress) return false
    info.value = progress
    for (const index of missingParts(progress, input.size)) {
      if (intent.value) break
      const offset = index * progress.partSize
      const content = encodeFile(bytes.subarray(offset, offset + progress.partSize))
      const ack = await admin.upload<UploadProgress>(path.value, 'PUT', { action: 'part', index, content })
      if (closed || !ack) return false
      info.value = ack
    }
    // 只在分片边界响应暂停、取消，防止暂存删除与在途分片并发。
    if (intent.value) {
      if (intent.value === 'cancel') await discard()
      return false
    }
    completing.value = true
    return await admin.write(path.value, 'PUT', { action: 'complete' }, '已校验并保存文件')
  } catch {
    if (!closed) error.value = '文件读取或分片校验失败，请重新选择文件。'
    return false
  } finally {
    completing.value = sending.value = false
    intent.value = ''
  }
}
</script>

<template>
  <a-modal visible title="上传文件" :ok-text="info ? '继续上传' : '上传'" :cancel-text="info ? '关闭' : '取消'"
    :on-before-ok="send" :ok-loading="sending" :ok-button-props="{ disabled: blocked }"
    :mask-closable="false" @cancel="emit('close')">
    <div class="stack">
      <input type="file" aria-label="选择文件" :disabled="!!info || sending || blocked" @change="pick">
      <span class="muted">上限 {{ formatSize(files.maxFileBytes) }}，可用 {{ formatSize(remaining) }}。仅上传获授权的文件。
        超过 12 KiB 自动分片，同一登录会话 15 分钟内可重选原文件续传。</span>
      <template v-if="info && file">
        <progress :value="info.receivedBytes" :max="file.size" aria-label="上传进度" />
        <div role="status">
          <span v-if="completing">正在校验并保存…</span>
          <span v-else-if="intent === 'cancel'">正在取消上传…</span>
          <span v-else-if="intent === 'pause'">当前分片完成后暂停…</span>
          <span v-else-if="!sending">已暂停 · </span>
          {{ formatSize(info.receivedBytes) }} / {{ formatSize(file.size) }} · 已收 {{ info.received.length }} / {{ info.totalParts }} 片
        </div>
        <span class="muted">暂存至 {{ new Date(info.expiresAt).toLocaleTimeString('zh-CN') }}。关闭窗口保留已收分片，取消上传会清除暂存。</span>
        <div class="toolbar">
          <a-button :disabled="!sending || completing || !!intent" @click="intent = 'pause'">暂停上传</a-button>
          <a-button status="danger" :disabled="completing || intent === 'cancel' || admin.stale" @click="cancel">取消上传</a-button>
        </div>
      </template>
      <a-alert v-if="error" type="error">{{ error }}</a-alert>
    </div>
  </a-modal>
</template>

<style scoped>
progress { width: 100%; accent-color: rgb(var(--primary-6)); }
</style>
