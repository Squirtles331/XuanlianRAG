<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { Message, type TableColumnData } from '@arco-design/web-vue'
import GiCellTag from '@/components/GiCell/GiCellTag.vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import { useAdmin } from '@/stores/admin'
import { appDraft, appPayload, appStatus, displayTime, states, type Application } from './operations'

interface Dictionary { id: string; name: string; enabled: boolean }
interface Issued { accessKey: string; secretKey: string }

const admin = useAdmin()
const applications = computed<Application[]>(() => admin.view.applications?.items ?? [])
const dictionaries = computed<Dictionary[]>(() => admin.view.dictionaries ?? [])
const filters = ref<{ search: string; state?: string }>({ search: '' })
const stateOptions = [
  { value: 'active', label: states.active, extra: 'success' },
  { value: 'disabled', label: states.disabled, extra: 'default' },
  { value: 'expired', label: states.expired, extra: 'error' },
] as const
const placeholder = '搜索应用名称或访问标识'
const queryColumns: ColumnItem<typeof filters.value>[] = [
  {
    field: 'search', type: 'input', label: placeholder, span: { xs: 24, sm: 10, xl: 6 },
    props: { placeholder, maxLength: undefined }, slots: { prefix: IconSearch },
  },
  {
    field: 'state', type: 'select', label: '应用状态', span: { xs: 12, sm: 6, xl: 4 },
    props: { placeholder: '应用状态', options: [...stateOptions] },
  },
]
const locked = computed(() => admin.stale || admin.busy)
const now = ref(Date.now())
let timer: number | undefined
onMounted(() => { timer = window.setInterval(() => { now.value = Date.now() }, 30000) })
const filtered = computed(() => applications.value.filter(item =>
  (!filters.value.state || appStatus(item, now.value) === filters.value.state) &&
  [item.name, item.accessKey].some(value => value.toLowerCase().includes(filters.value.search.trim().toLowerCase())),
))
const columns: TableColumnData[] = [
  { title: '应用名称', dataIndex: 'name', slotName: 'identity', width: 245 },
  { title: '只读授权范围', dataIndex: 'scopes', slotName: 'scopes', width: 200 },
  { title: '有效期至', dataIndex: 'expiresAt', slotName: 'expiry', width: 190 },
  { title: '状态', dataIndex: 'enabled', slotName: 'state', width: 106 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', fixed: 'right', width: 208 },
]
const open = ref(false)
const original = ref<Application>()
const draft = ref(appDraft())
const details = ref<Application>()
const issued = shallowRef<Issued | null>(null)
const revision = ref(0)

function edit(row?: Application) {
  original.value = row
  draft.value = appDraft(row)
  revision.value = admin.view.revision
  open.value = true
}

async function save() {
  if (locked.value) return
  if (revision.value !== admin.view.revision) return Message.warning('数据已更新，请关闭并重新编辑')
  const row = original.value
  let payload
  try {
    payload = appPayload(draft.value, row)
  } catch (error) {
    return Message.warning((error as Error).message)
  }
  const saved = row
    ? await admin.write('/applications/' + row.id, 'PUT', payload, '已更新应用')
    : await admin.write('/applications', 'POST', payload, '已创建应用')
  if (!saved) return
  open.value = false
  if (!row) {
    issued.value = admin.takeIssued<Issued>()
    reset()
  }
}

function reset() {
  filters.value = { search: '' }
}

async function rotate(row: Application) {
  if (locked.value || appStatus(row) === 'expired') return
  if (await admin.write('/applications/' + row.id, 'PUT', { action: 'rotate' }, '已重置密钥')) {
    issued.value = admin.takeIssued<Issued>()
  }
}

async function copy(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    Message.success('已复制')
  } catch {
    Message.warning('浏览器未允许剪贴板访问，请选择文本手动复制')
  }
}

function dictionaryName(id: string) {
  const match = dictionaries.value.find(item => item.id === id)
  return (match?.name ?? id) + (match?.enabled ? '' : '（已停用）')
}

onBeforeUnmount(() => {
  clearInterval(timer)
  issued.value = null
})
</script>

<template>
  <GiForm v-model="filters" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 6, xl: 3 } }" @reset="reset" />
  <PanelTable :rows="filtered" :columns="columns">
    <template #toolbar>
      <a-button type="primary" :disabled="locked || applications.length >= 128" @click="edit()">
        <template #icon><icon-plus /></template>新增应用
      </a-button>
    </template>
    <template #identity="{ record }">
      <a-link @click="details = record">{{ record.name }}</a-link>
      <div class="dev-meta">{{ record.accessKey }}</div>
    </template>
    <template #scopes="{ record }">
      <a-space wrap>
        <a-tag v-if="record.scopes.includes('status')" color="arcoblue">服务状态</a-tag>
        <a-tag v-if="record.dictionaryIds.length">{{ record.dictionaryIds.length }} 个字典</a-tag>
      </a-space>
    </template>
    <template #expiry="{ record }">{{ displayTime(record.expiresAt) }}</template>
    <template #state="{ record }">
      <GiCellTag :dict="stateOptions" :value="appStatus(record, now)" />
    </template>
    <template #actions="{ record }">
      <div class="dev-actions">
        <a-link @click="details = record">详情</a-link>
        <a-link :disabled="locked" @click="edit(record)">编辑</a-link>
        <a-popconfirm content="重置后旧密钥立即失效，确认重置？" @ok="rotate(record)">
          <a-link :disabled="locked || appStatus(record, now) === 'expired'">重置密钥</a-link>
        </a-popconfirm>
        <a-popconfirm :content="'删除「' + record.name + '」后所有调用立即失效，确认删除？'"
          @ok="admin.write('/applications/' + record.id, 'DELETE', undefined, '已删除应用')">
          <a-link status="danger" :disabled="locked">删除</a-link>
        </a-popconfirm>
      </div>
    </template>
  </PanelTable>

  <a-drawer :visible="open" @cancel="open = false" :title="original ? '编辑应用' : '新增应用'" width="min(480px, 100vw)"
    :mask-closable="false" :ok-loading="admin.busy" :ok-button-props="{ disabled: admin.stale }"
    :ok-text="original ? '保存' : '创建并签发密钥'" @ok="save">
    <a-form :model="draft" layout="vertical">
      <a-form-item label="应用名称" required>
        <a-input v-model="draft.name" placeholder="请输入应用名称" :max-length="48" show-word-limit />
      </a-form-item>
      <a-form-item label="有效期至" required extra="按本机时区显示，过期后停止授权。">
        <a-date-picker v-model="draft.expiry" value-format="timestamp" show-time :allow-clear="false" />
      </a-form-item>
      <a-form-item label="启用应用"><a-switch v-model="draft.enabled" /></a-form-item>
      <a-form-item label="只读授权范围" required>
        <a-checkbox v-model="draft.service">读取服务状态</a-checkbox>
      </a-form-item>
      <a-form-item label="读取指定字典" extra="最多 32 个字典，仅返回已启用的字典项。">
        <a-select v-model="draft.dictionaryIds" multiple allow-search allow-clear placeholder="选择字典">
          <a-option v-for="item in dictionaries" :key="item.id" :value="item.id"
            :disabled="!item.enabled && !original?.dictionaryIds.includes(item.id)">
            {{ dictionaryName(item.id) }} · {{ item.id }}
          </a-option>
        </a-select>
      </a-form-item>
    </a-form>
  </a-drawer>

  <a-drawer :visible="!!details" title="应用详情" width="min(500px, 100vw)" :footer="false" @cancel="details = undefined">
    <div v-if="details" class="stack">
      <a-descriptions :column="1" bordered>
        <a-descriptions-item label="应用名称">{{ details.name }}</a-descriptions-item>
        <a-descriptions-item label="状态"><GiCellTag :dict="stateOptions" :value="appStatus(details, now)" /></a-descriptions-item>
        <a-descriptions-item label="创建时间">{{ displayTime(details.createdAt) }}</a-descriptions-item>
        <a-descriptions-item label="最近签发">{{ displayTime(details.rotatedAt) }}</a-descriptions-item>
        <a-descriptions-item label="有效期至">{{ displayTime(details.expiresAt) }}</a-descriptions-item>
      </a-descriptions>
      <strong>访问标识 AK</strong>
      <div class="key"><code>{{ details.accessKey }}</code><a-link @click="copy(details.accessKey)">复制</a-link></div>
      <strong>已授权的只读接口</strong>
      <code v-if="details.scopes.includes('status')">GET /api/v1/system/open/status</code>
      <div v-for="id in details.dictionaryIds" :key="id">
        <p>{{ dictionaryName(id) }}</p>
        <code>GET /api/v1/system/open/dictionaries/{{ id }}/options</code>
      </div>
    </div>
  </a-drawer>

  <a-modal :visible="!!issued" title="保存应用凭据" ok-text="我已保存" :hide-cancel="true" :mask-closable="false"
    :esc-to-close="false" :closable="false" width="min(540px, 94vw)" unmount-on-close @ok="issued = null">
    <div v-if="issued" class="stack">
      <a-alert type="warning">访问密钥仅显示一次。请妥善保管，不要写入日志或网址。</a-alert>
      <strong>访问标识 AK</strong>
      <div class="key"><code>{{ issued.accessKey }}</code><a-link @click="copy(issued.accessKey)">复制</a-link></div>
      <strong>访问密钥 SK</strong>
      <div class="key"><code>{{ issued.secretKey }}</code><a-link @click="copy(issued.secretKey)">复制</a-link></div>
    </div>
  </a-modal>
</template>

<style scoped>
.key { display: flex; align-items: center; gap: 12px; justify-content: space-between; background: var(--color-fill-2); padding: 10px; }
.key .arco-link { flex-shrink: 0; }
code { overflow-wrap: anywhere; font-size: 13px; }
</style>
