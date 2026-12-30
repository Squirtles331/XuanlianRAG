<script setup lang="ts">
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import ObjectStore from './ObjectStore.vue'
import { validStorage, type StorageSettings } from './model'

defineOptions({ name: 'ContentStorage' })
const admin = useAdmin()
const props = defineProps<{ storage: StorageSettings }>()
const draft = ref<StorageSettings>({ ...props.storage })
const valid = computed(() => validStorage(draft.value))
const confirming = ref(false)
const reducing = computed(() => !draft.value.uploadEnabled && props.storage.uploadEnabled
  || draft.value.maxFileKiB < props.storage.maxFileKiB
  || draft.value.quotaKiB < props.storage.quotaKiB)
function reset() {
  confirming.value = false
  draft.value = { ...props.storage }
}
async function save() {
  if (!valid.value || admin.stale || admin.busy) return false
  // 对象存储与本机配额独立保存，写入对象存储后保留本机配置未提交的改动。
  const saved = await admin.write('/storage', 'PUT', { ...draft.value }, '存储配置已保存')
  if (saved) reset()
  return saved
}
function submit() {
  if (reducing.value) confirming.value = true
  else void save()
}
</script>

<template>
  <div class="storage-grid">
  <section class="panel stack">
    <div class="toolbar">
      <h2 class="panel-title">本机存储</h2>
      <a-tag :color="props.storage.uploadEnabled ? 'green' : 'orange'">
        {{ props.storage.uploadEnabled ? '允许上传' : '已暂停上传' }}
      </a-tag>
    </div>
    <a-alert>存储配置对当前空间的所有用户生效。回收站中的文件仍占用空间，降低限额不会删除已有文件。</a-alert>
    <a-form :model="draft" layout="vertical" class="settings" @submit-success="submit">
      <a-form-item label="允许上传文件" extra="关闭后，用户仍可以预览和下载已有文件。">
        <a-switch v-model="draft.uploadEnabled" aria-label="允许上传文件" />
      </a-form-item>
      <a-form-item label="单文件上限" required extra="可设置为 1 至 320 KiB。">
        <a-input-number v-model="draft.maxFileKiB" :min="1" :max="320" :precision="0" mode="button" aria-label="单文件上限">
          <template #suffix>KiB</template>
        </a-input-number>
      </a-form-item>
      <a-form-item label="每人配额" required extra="个人配额最高 512 KiB，所有用户合计最多 1 MiB。">
        <a-input-number v-model="draft.quotaKiB" :min="1" :max="512" :precision="0" mode="button" aria-label="每人配额">
          <template #suffix>KiB</template>
        </a-input-number>
      </a-form-item>
      <a-alert v-if="!valid" type="error">请填写有效的整数上限，每人配额不能小于单文件上限。</a-alert>
      <a-space class="footer">
        <a-button html-type="submit" type="primary" :disabled="admin.busy || admin.stale || !valid">保存存储配置</a-button>
        <a-button @click="reset">重置</a-button>
      </a-space>
    </a-form>
    <a-modal v-model:visible="confirming" title="确认收紧存储限制" width="min(440px, 94vw)"
      :ok-loading="admin.busy" :ok-button-props="{ disabled: admin.stale }"
      :on-before-ok="save">
      此操作将影响所有用户的后续上传，已保存的文件会保留。确认生效吗？
    </a-modal>
  </section>
  <ObjectStore />
  </div>
</template>
<style scoped>
.storage-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 440px), 1fr)); gap: 14px; }
.settings { max-width: 460px; }
.footer { margin-top: 10px; }
</style>
