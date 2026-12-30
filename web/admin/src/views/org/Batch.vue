<script setup lang="ts">
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import { labels, previewImport, type Directory, type Entry } from './model'

defineOptions({ name: 'OrgBatch' })
const props = defineProps<{ action: 'import' | 'export' | 'grant'; section: 'users' | 'departments' | 'roles'; roleId?: string }>()
const emit = defineEmits<{ close: [] }>()
const admin = useAdmin()
const source = computed(() => admin.view as typeof admin.view & Directory)
const label = labels[props.section]
const revision = admin.view.revision
const disabled = computed(() => !admin.view.admin || admin.stale || admin.view.revision !== revision || !admin.canEdit(props.section))
const role = ref(props.roleId || source.value.roles[0]?.id)
const assign = ref(true)
const members = ref<string[]>([])
const preview = ref<Entry[]>([])
const raw = ref('')
const error = ref('')
const reading = ref(false)
const titles = { import: '导入' + label, export: '导出' + label, grant: '批量授权' }
const operations = { import: '确认追加', export: '下载 JSON', grant: '应用更改' }
function download(rows: Entry[], name: string) {
  const link = document.createElement('a')
  const url = URL.createObjectURL(new Blob([JSON.stringify({ rows }, null, 2)], { type: 'application/json' }))
  link.href = url
  link.download = name + '.json'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
function template() {
  const example = props.section === 'users'
    ? { id: crypto.randomUUID(), name: '示例用户', departmentId: '', roleIds: [], enabled: false }
    : { id: 'workshop', name: '示例车间', parentId: '', sort: 10, enabled: true }
  download([example], props.section + '-template')
}
async function pick(event: Event) {
  if (props.section === 'roles') return
  error.value = raw.value = ''
  preview.value = []
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (!file.size || file.size > 512 * 1024) {
    error.value = '请选择 512 KiB 以内的非空 JSON 文件。'
    return
  }
  reading.value = true
  try {
    const bytes = await file.arrayBuffer()
    if (!input.isConnected || input.files?.[0] !== file) return
    const content = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
    preview.value = previewImport(content, props.section)
    // 服务端需检查重复字段，必须保留原文，不能把解析后的对象重新序列化。
    raw.value = content
  } catch {
    error.value = '文件格式无效，请按模板提供 1 到 256 条 UTF-8 JSON 记录。'
  } finally {
    reading.value = false
  }
}
async function confirm() {
  if (disabled.value || reading.value || admin.busy) return false
  if (props.action === 'export') {
    download(source.value[props.section], props.section + '-' + Date.now())
    return true
  }
  if (props.action === 'import') {
    if (!raw.value) {
      error.value = '请选择文件并核对导入预览。'
      return false
    }
    return admin.write('/imports/' + props.section, 'POST', raw.value, label + '已导入')
  }
  if (!role.value || !members.value.length) {
    error.value = '请选择角色和至少一名用户。'
    return false
  }
  return admin.write('/grants/' + encodeURIComponent(role.value), 'POST', {
    userIds: members.value, assign: assign.value,
  }, '批量授权已更新')
}
</script>

<template>
  <a-modal :visible="true" :title="titles[action]" width="min(530px, 95vw)" :ok-text="operations[action]"
    :mask-closable="false" :on-before-ok="confirm" :ok-button-props="{ disabled: disabled || reading }"
    @cancel="emit('close')" @ok="emit('close')">
    <a-form v-if="action === 'grant'" :model="{}" layout="vertical">
      <a-form-item label="指定角色">
        <a-select v-model="role" allow-search>
          <a-option v-for="row in source.roles" :key="row.id" :value="row.id">{{ row.name }} · {{ row.id }}</a-option>
        </a-select>
      </a-form-item>
      <a-form-item label="操作方式">
        <a-radio-group v-model="assign">
          <a-radio :value="true">分配角色</a-radio>
          <a-radio :value="false">移除角色</a-radio>
        </a-radio-group>
      </a-form-item>
      <a-form-item label="选择用户" extra="只更改所选用户的指定角色，保留其余授权。">
        <a-select v-model="members" multiple allow-search allow-clear placeholder="按姓名或标识搜索">
          <a-option v-for="item in source.users" :key="item.id" :value="item.id">{{ item.name }} · {{ item.id }}</a-option>
        </a-select>
      </a-form-item>
    </a-form>
    <a-alert v-else-if="action === 'export'" type="warning">
      将导出当前授权范围内的全部 {{ source[section].length }} 条{{ label }}记录。请妥善保管文件。
    </a-alert>
    <div v-else class="stack">
      <a-alert>仅追加新记录。整批校验通过后一次保存，发现重复标识时将取消整批导入。</a-alert>
      <div class="toolbar">
        <input type="file" aria-label="选择 JSON 文件" accept=".json,application/json" :disabled="reading" @change="pick" />
        <a-button type="text" @click="template">下载导入模板</a-button>
      </div>
      <template v-if="preview.length">
        <strong>即将追加 {{ preview.length }} 条{{ label }}记录</strong>
        <div class="previews">
          <div v-for="(item, i) in preview" :key="i">
            {{ item.name }} · {{ item.id }} · {{ item.enabled ? '启用' : '停用' }}
            <span v-if="'roleIds' in item && Array.isArray(item.roleIds)"> · {{ item.roleIds.join('、') || '无角色' }}</span>
          </div>
        </div>
      </template>
    </div>
    <a-alert v-if="disabled" type="warning">授权或数据已变更，请关闭并刷新。</a-alert>
    <a-alert v-else-if="error" type="error">{{ error }}</a-alert>
  </a-modal>
</template>

<style scoped>
.previews { max-height: 260px; overflow: auto; overflow-wrap: anywhere; font-size: 13px; line-height: 2; }
input { min-width: 0; max-width: 100%; }
</style>
