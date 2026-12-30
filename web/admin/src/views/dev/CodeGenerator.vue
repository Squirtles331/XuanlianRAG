<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { Message, type TableColumnData } from '@arco-design/web-vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import { useAdmin } from '@/stores/admin'
import {
  examples, planDraft, planPayload, rename, structure, synchronize, types, type Plan, type Source,
} from './plans'

const admin = useAdmin()
const plans = computed<Plan[]>(() => admin.view.generator?.plans ?? [])
const locked = computed(() => admin.stale || admin.busy)
const filters = ref({ search: '' })
const placeholder = '搜索方案、表名、包或实体类'
const queryColumns: ColumnItem<typeof filters.value>[] = [
  {
    field: 'search', type: 'input', label: placeholder, span: { xs: 24, sm: 10, xl: 6 },
    props: { placeholder, maxLength: undefined }, slots: { prefix: IconSearch },
  },
]
const filtered = computed(() => plans.value.filter(plan =>
  [plan.name, plan.table, plan.className, plan.packageName].some(v => v.toLowerCase().includes(filters.value.search.trim().toLowerCase())),
))
const columns: TableColumnData[] = [
  { title: '方案名称', dataIndex: 'name', width: 164 },
  { title: '表名', dataIndex: 'table', width: 176 },
  { title: '实体类', dataIndex: 'className', slotName: 'entity', width: 202 },
  { title: '字段数', dataIndex: 'columns', slotName: 'count', width: 92 },
  { title: '生成内容', dataIndex: 'client', slotName: 'targets', width: 228 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', width: 202, fixed: 'right' },
]

const visible = ref(false)
const original = ref<Plan>()
const draft = ref(planDraft())
const revision = ref(0)
const example = ref(0)
const json = ref('')
const report = ref('')
const syncOpen = ref(false)
const fields = ref<HTMLElement>()

function fill() {
  json.value = structure(draft.value)
  report.value = ''
}

function edit(plan?: Plan) {
  original.value = plan
  draft.value = planDraft(plan)
  revision.value = admin.view.revision
  example.value = 0
  syncOpen.value = false
  fill()
  visible.value = true
}

function apply() {
  draft.value = planDraft(undefined, example.value)
  fill()
}

function sync() {
  try {
    const { table, columns, kept } = synchronize(json.value, draft.value.columns)
    const removed = draft.value.columns.length - kept
    draft.value.table = table
    draft.value.columns = columns
    report.value = '已同步 ' + columns.length + ' 列，新增 ' + (columns.length - kept) + ' 列，移除 ' + removed + ' 列。'
  } catch {
    report.value = ''
    Message.warning('请核对表名和列定义，共 2 至 32 列，首列须为不可空的 id BIGINT。')
  }
}

async function add() {
  draft.value.columns.push({ name: '', property: '', type: 'VARCHAR', nullable: false })
  await nextTick()
  fields.value?.lastElementChild?.querySelector('input')?.focus()
}

async function save() {
  if (locked.value) return
  if (revision.value !== admin.view.revision) return Message.warning('数据已更新，请关闭并重新编辑')
  let payload
  try {
    payload = planPayload(draft.value)
  } catch (error) {
    return Message.warning((error as Error).message)
  }
  const plan = original.value
  const saved = plan
    ? await admin.write('/generator/' + plan.id, 'PUT', payload, '已更新方案')
    : await admin.write('/generator', 'POST', payload, '已保存方案')
  if (saved) {
    visible.value = false
    if (!plan) filters.value.search = ''
  }
}

const previewPlan = ref<Plan>()
const files = ref<Source[]>([])
const selected = ref(0)
let active = true
const urls = new Set<string>()

async function preview(plan: Plan) {
  const data = await admin.read<{ files: Source[] }>('/generator/' + plan.id + '/preview')
  if (!data || !active) return
  if (!data.files?.length) return Message.warning('未读取到预览文件')
  selected.value = 0
  files.value = data.files
  previewPlan.value = plan
}

function closePreview() {
  files.value = []
  previewPlan.value = undefined
}

async function download(plan: Plan) {
  const data = await admin.read<{ name: string; content: string }>('/generator/' + plan.id + '/archive')
  if (!data || !active) return
  try {
    const bytes = Uint8Array.from(atob(data.content), char => char.charCodeAt(0))
    const url = URL.createObjectURL(new Blob([bytes], { type: 'application/zip' }))
    urls.add(url)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = data.name
    anchor.click()
    setTimeout(() => {
      URL.revokeObjectURL(url)
      urls.delete(url)
    }, 2000)
  } catch {
    Message.error('无法下载压缩包，请刷新后重试')
  }
}

onBeforeUnmount(() => {
  active = false
  for (const url of urls) URL.revokeObjectURL(url)
})
</script>

<template>
  <GiForm v-model="filters" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 6, xl: 3 } }" @reset="filters.search = ''" />
  <PanelTable :rows="filtered" :columns="columns">
    <template #toolbar>
      <a-button type="primary" :disabled="locked || plans.length >= 32" @click="edit()">
        <template #icon><icon-plus /></template>新增方案
      </a-button>
      <span class="muted">本机方案 {{ plans.length }} / 32</span>
    </template>
    <template #entity="{ record }">
      {{ record.className }}<div class="dev-meta">{{ record.packageName }}</div>
    </template>
    <template #count="{ record }">{{ record.columns.length }}</template>
    <template #targets="{ record }">
      <a-space wrap>
        <a-tag color="arcoblue">Java + SQL</a-tag>
        <a-tag v-if="record.client" color="green">Vue 3 + TS</a-tag>
      </a-space>
    </template>
    <template #actions="{ record }">
      <div class="dev-actions">
        <a-link :disabled="locked" @click="preview(record)">预览</a-link>
        <a-link :disabled="locked" @click="download(record)">下载 ZIP</a-link>
        <a-link :disabled="locked" @click="edit(record)">编辑</a-link>
        <a-popconfirm :content="'确认删除「' + record.name + '」？已下载的文件不受影响。'"
          @ok="admin.write('/generator/' + record.id, 'DELETE', undefined, '已删除方案')">
          <a-link status="danger" :disabled="locked">删除</a-link>
        </a-popconfirm>
      </div>
    </template>
  </PanelTable>
  <p class="muted caption">从离线表结构生成 Java、SQL 和前端源码。可预览并下载 ZIP，生成时不会连接数据库。</p>

  <a-drawer :visible="visible" :title="original ? '编辑方案' : '新增方案'" width="min(880px, 100vw)" :mask-closable="false"
    :ok-loading="admin.busy" :ok-button-props="{ disabled: admin.stale }" ok-text="保存方案" @ok="save" @cancel="visible = false">
    <div class="stack">
      <div v-if="!original" class="toolbar">
        <span>本地样例</span>
        <a-select v-model="example" class="examples" aria-label="本地样例">
          <a-option v-for="(item, i) in examples" :key="i" :value="i">{{ item.name || '手工定义' }}</a-option>
        </a-select>
        <a-button @click="apply">应用样例</a-button>
      </div>
      <a-form :model="draft" layout="vertical">
        <div class="grid">
          <a-form-item label="方案名称" required><a-input v-model="draft.name" :max-length="48" /></a-form-item>
          <a-form-item label="表名" required><a-input v-model="draft.table" :max-length="48" /></a-form-item>
          <a-form-item label="Java 包名" required><a-input v-model="draft.packageName" :max-length="90" /></a-form-item>
          <a-form-item label="实体类名" required><a-input v-model="draft.className" :max-length="40" /></a-form-item>
        </div>
        <a-checkbox v-model="draft.client">生成 Vue 3 页面与 TypeScript 客户端</a-checkbox>
      </a-form>
      <div class="toolbar">
        <strong>字段绑定</strong>
        <span class="muted">{{ draft.columns.length }} / 32</span><span class="spacer" />
        <a-button @click="syncOpen = !syncOpen">{{ syncOpen ? '收起结构' : '表结构 JSON' }}</a-button>
        <a-button type="primary" :disabled="draft.columns.length >= 32" @click="add">
          <template #icon><icon-plus /></template>添加字段
        </a-button>
      </div>
      <div v-if="syncOpen" class="sync stack">
        <span class="muted">可粘贴离线导出的 JSON。同步将保留同名列的属性绑定，移除缺失列，仅在保存方案后生效。</span>
        <a-textarea v-model="json" :auto-size="{ minRows: 6, maxRows: 12 }" :max-length="16384" aria-label="表结构 JSON" />
        <div class="toolbar">
          <a-button type="primary" @click="sync">同步结构</a-button>
          <a-button @click="fill">从字段填入</a-button>
          <span role="status">{{ report }}</span>
        </div>
      </div>
      <div ref="fields" class="bindings">
        <div class="field heading"><span>列名</span><span>Java 属性名</span><span>列类型 / Java 类型</span><span>可空</span></div>
        <div v-for="(col, i) in draft.columns" :key="i" class="field">
          <a-input :model-value="col.name" :readonly="i === 0" :max-length="48" :aria-label="'字段 ' + (i + 1) + ' 列名'"
            placeholder="列名" @input="rename(col, $event)" />
          <a-input v-model="col.property" :readonly="i === 0" :max-length="48" :aria-label="'字段 ' + (i + 1) + ' 属性名'" placeholder="属性名" />
          <a-select v-model="col.type" :disabled="i === 0" :aria-label="'字段 ' + (i + 1) + ' 类型'">
            <a-option v-for="(java, type) in types" :key="type" :value="type">{{ type }} → {{ java }}</a-option>
          </a-select>
          <a-checkbox v-model="col.nullable" :disabled="i === 0" :aria-label="'字段 ' + (i + 1) + ' 可空'"><span class="mobile">可空</span></a-checkbox>
          <a-link v-if="i" status="danger" :disabled="draft.columns.length <= 2" @click="draft.columns.splice(i, 1)">移除</a-link>
          <a-tag v-else color="arcoblue">主键</a-tag>
        </div>
      </div>
    </div>
  </a-drawer>

  <a-drawer :visible="!!previewPlan" title="代码预览" width="min(1050px, 100vw)" ok-text="下载 ZIP" cancel-text="关闭"
    :ok-loading="admin.busy" @ok="previewPlan && download(previewPlan)" @cancel="closePreview">
    <div v-if="previewPlan" class="stack">
      <a-select v-model="selected" aria-label="预览文件">
        <a-option v-for="(file, i) in files" :key="file.path" :value="i">{{ file.path }}</a-option>
      </a-select>
      <pre :key="selected" tabindex="0">{{ files[selected]?.content }}</pre>
    </div>
  </a-drawer>
</template>

<style scoped>
.caption { font-size: 12px; margin: 16px 0 0; }
.examples { width: 150px; }
.grid { width: 100%; display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 0 16px; }
.sync { padding: 12px; background: var(--color-fill-1); }
.field { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,1fr) minmax(200px,1.35fr) 48px 48px; gap: 10px; padding: 9px; align-items: center; border-bottom: 1px solid var(--color-border-1); }
.heading { background: var(--color-fill-2); color: var(--color-text-2); }
.mobile { display: none; }
pre { max-height: calc(100dvh - 224px); overflow: auto; border-radius: 4px; padding: 16px; margin: 0; background: var(--color-fill-2); font: 13px/1.65 Consolas, monospace; }
@media (max-width: 760px) {
  .grid { grid-template-columns: 1fr; }
  .field { grid-template-columns: repeat(2, minmax(0,1fr)); padding: 12px 0; }
  .field .arco-select { grid-column: 1 / -1; }
  .heading { display: none; }
  .mobile { display: inline; }
}
</style>
