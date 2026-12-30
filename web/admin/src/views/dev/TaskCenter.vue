<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Message, type TableColumnData } from '@arco-design/web-vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import { useAdmin } from '@/stores/admin'
import {
  cronValue, displayTime, handlers, presets, retryBlock, statuses, taskDraft, taskPayload, triggers,
  type Job, type Batch,
} from './operations'

const { logsMode } = defineProps<{ logsMode: boolean }>()
const router = useRouter()
const admin = useAdmin()
const locked = computed(() => admin.stale || admin.busy)
const jobs = computed<Job[]>(() => admin.view.tasks?.jobs ?? [])
const logs = computed<Batch[]>(() => admin.view.tasks?.logs ?? [])
const filters = ref<{ search: string; state?: string; trigger?: string }>({ search: '' })
const pending = computed(() => new Set(logs.value.filter(row => row.status === 'PENDING').map(row => row.taskId)))
const handlerHelp = {
  inventory: '统计用户、部门、角色、字典和公告数量。',
  storage: '检查个人配额和单文件容量，包含回收站。',
  audit: '核对管理数据之间的关联和可用账号数。',
}
const jobStates = { true: '已启用', false: '已停用' }
const placeholder = logsMode ? '搜索任务、批次或结果' : '搜索任务名称或处理器'
const queryColumns: ColumnItem<typeof filters.value>[] = [
  {
    field: 'search', type: 'input', label: placeholder, span: { xs: 24, sm: 10, xl: 6 },
    props: { placeholder, maxLength: undefined }, slots: { prefix: IconSearch },
  },
  {
    field: 'state', type: 'select', label: '筛选状态', span: { xs: 12, sm: 5, xl: 4 },
    props: { placeholder: '全部状态', options: Object.entries(logsMode ? statuses : jobStates).map(([value, label]) => ({ value, label })) },
  },
  {
    field: 'trigger', type: 'select', label: '触发方式', show: logsMode, span: { xs: 12, sm: 5, xl: 4 },
    props: { placeholder: '触发方式', options: Object.entries(triggers).map(([value, label]) => ({ value, label })) },
  },
]
const stateColors = { SUCCESS: 'green', PENDING: 'orange', STOPPED: 'gray', FAILED: 'red' }
const columns: TableColumnData[] = logsMode ? [
  { title: '任务名称 / 批次', dataIndex: 'name', slotName: 'name', width: 205 },
  { title: '触发方式', dataIndex: 'source', width: 115 },
  { title: '状态', dataIndex: 'state', slotName: 'state', width: 100 },
  { title: '入队时间', dataIndex: 'queued', width: 184 },
  { title: '结果摘要', dataIndex: 'summary', ellipsis: true, tooltip: true, width: 280 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', width: 130, fixed: 'right' },
] : [
  { title: '任务名称', dataIndex: 'name', slotName: 'name', width: 185 },
  { title: '内置处理器', dataIndex: 'processor', width: 150 },
  { title: '调度方式', dataIndex: 'frequency', width: 238 },
  { title: '状态', dataIndex: 'state', slotName: 'state', width: 106 },
  { title: '下次执行', dataIndex: 'next', width: 188 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', width: 206, fixed: 'right' },
]

function matches(...values: string[]) {
  return values.some(value => value.toLowerCase().includes(filters.value.search.trim().toLowerCase()))
}

const filtered = computed(() => {
  if (logsMode) {
    return logs.value.filter(log =>
      (!filters.value.trigger || log.trigger === filters.value.trigger) && (!filters.value.state || log.status === filters.value.state)
      && matches(log.name, log.id, log.taskId, log.summary, handlers[log.handler]),
    ).map(log => ({
      ...log, state: statuses[log.status], color: stateColors[log.status], source: triggers[log.trigger],
      queued: displayTime(log.queuedAt), block: retryBlock(log, jobs.value, logs.value),
    }))
  }
  return jobs.value.filter(job =>
    (!filters.value.state || String(job.enabled) === filters.value.state) && matches(job.id, job.name, handlers[job.handler]),
  ).map(job => ({
    ...job, processor: handlers[job.handler], state: job.enabled ? '已启用' : '已停用',
    color: job.enabled ? 'green' : 'gray', next: displayTime(job.nextRunAt),
    frequency: job.schedule === 'fixed' ? '每 ' + job.expression + ' 秒' : 'Cron · ' + job.expression + ' UTC',
  }))
})

function reset() {
  filters.value = { search: '' }
}

const open = ref(false)
const original = ref<Job>()
const revision = ref(0)
const draft = ref(taskDraft())
const details = ref<Batch>()
function edit(job?: Job) {
  original.value = job
  draft.value = taskDraft(job)
  revision.value = admin.view.revision
  open.value = true
}

async function save() {
  if (locked.value) return
  if (revision.value !== admin.view.revision) return Message.warning('数据已更新，请关闭并重新编辑')
  const job = original.value
  let payload
  try {
    payload = taskPayload(draft.value, !!job)
  } catch (error) {
    return Message.warning((error as Error).message)
  }
  const saved = job
    ? await admin.write('/tasks/' + job.id, 'PUT', payload, '已更新任务并重新计算计划')
    : await admin.write('/tasks', 'POST', payload, '已新增任务')
  if (saved) {
    open.value = false
    if (!job) reset()
  }
}

const messages = {
  enable: '已启用任务', disable: '已停用任务', run: '已排队，8 秒后执行', stop: '已停止批次', retry: '重试已排队，8 秒后执行',
}
async function command(id: string, action: keyof typeof messages, logId?: string) {
  if (locked.value) return
  const saved = await admin.write('/tasks/' + id, 'PUT', logId ? { action, logId } : { action }, messages[action])
  if (saved && action === 'run') await router.push({ name: 'taskLogs' })
  if (saved && action === 'retry') reset()
}

// 仅对手动触发的待执行批次做一次预计完成后的回读。编辑、筛选或确认操作时不刷新快照。
watch(logs, (items, _, cleanup) => {
  if (!logsMode) return
  const delays = items.filter(item => item.status === 'PENDING' && item.trigger !== 'SCHEDULED')
    .map(item => Date.parse(item.runAt) + 1600 - Date.now()).filter(delay => delay > 0 && delay < 15000)
  if (!delays.length) return
  const timer = setTimeout(() => {
    if (!document.hidden && !locked.value && !details.value && !filters.value.search && !filters.value.state && !filters.value.trigger
      && !document.querySelector('input:focus,.arco-popconfirm,.arco-modal-wrapper,.arco-drawer-wrapper')) void admin.refresh()
  }, Math.min(...delays))
  cleanup(() => clearTimeout(timer))
}, { immediate: true })
</script>

<template>
  <GiForm v-model="filters" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 4, xl: 3 } }" @reset="reset" />
  <PanelTable :columns="columns" :rows="filtered">
    <template #toolbar>
      <a-button v-if="!logsMode" type="primary" :disabled="locked || jobs.length >= 32" @click="edit()">
        <template #icon><icon-plus /></template>新增任务
      </a-button>
      <a-button @click="router.push({ name: logsMode ? 'tasks' : 'taskLogs' })">
        {{ logsMode ? '查看任务' : '查看日志' }}
      </a-button>
    </template>
    <template #name="{ record }">
      <span>{{ record.name }}</span>
      <div v-if="logsMode" class="dev-meta">批次 {{ record.id.slice(0, 8) }}</div>
      <div v-else-if="pending.has(record.id)" class="dev-meta">待执行</div>
    </template>
    <template #state="{ record }"><a-tag :color="record.color">{{ record.state }}</a-tag></template>
    <template #actions="{ record }">
      <div v-if="logsMode" class="dev-actions">
        <a-link @click="details = record">详情</a-link>
        <a-popconfirm v-if="record.status === 'PENDING'" content="确认停止本批次？后续计划不受影响。"
          @ok="command(record.taskId, 'stop', record.id)">
          <a-link status="danger" :disabled="locked">停止</a-link>
        </a-popconfirm>
        <template v-else-if="['FAILED', 'STOPPED'].includes(record.status)">
          <a-tooltip v-if="record.block" :content="record.block"><span class="muted">重试</span></a-tooltip>
          <a-popconfirm v-else content="每个批次仅能重试一次，确认重新巡检？" @ok="command(record.taskId, 'retry', record.id)">
            <a-link :disabled="locked">重试</a-link>
          </a-popconfirm>
        </template>
      </div>
      <div v-else class="dev-actions">
        <a-link :disabled="locked || !record.enabled || pending.has(record.id)" @click="command(record.id, 'run')">执行一次</a-link>
        <a-link :disabled="locked || pending.has(record.id)" @click="edit(record)">编辑</a-link>
        <a-popconfirm v-if="record.enabled" content="停用将停止待执行批次，确认停用？" @ok="command(record.id, 'disable')">
          <a-link :disabled="locked">停用</a-link>
        </a-popconfirm>
        <a-link v-else :disabled="locked" @click="command(record.id, 'enable')">启用</a-link>
        <a-popconfirm content="删除将停止待执行批次并保留历史日志，确认删除？"
          @ok="admin.write('/tasks/' + record.id, 'DELETE', undefined, '已删除任务')">
          <a-link status="danger" :disabled="locked">删除</a-link>
        </a-popconfirm>
      </div>
    </template>
  </PanelTable>
  <p class="muted caption">
    {{ logsMode ? '最多保留最近 200 条批次，待执行项优先保留。' : '最多 32 项本机巡检。Cron 按 UTC 计算。' }}列表时间按本机时区显示。
  </p>
  <a-drawer :visible="open" :title="original ? '编辑任务' : '新增任务'" width="min(500px, 100vw)" :mask-closable="false"
    :ok-loading="admin.busy" :ok-button-props="{ disabled: admin.stale }" ok-text="保存" @ok="save" @cancel="open = false">
    <a-form :model="draft" layout="vertical">
      <a-form-item label="任务名称" required>
        <a-input v-model="draft.name" :max-length="48" show-word-limit placeholder="请输入任务名称" />
      </a-form-item>
      <a-form-item label="内置处理器" :extra="handlerHelp[draft.handler]" required>
        <a-select v-model="draft.handler">
          <a-option v-for="(title, key) in handlers" :key="key" :value="key">{{ title }}</a-option>
        </a-select>
      </a-form-item>
      <a-form-item label="调度方式" required>
        <a-radio-group v-model="draft.schedule" type="button">
          <a-radio value="fixed">固定频率</a-radio><a-radio value="cron">Cron 表达式</a-radio>
        </a-radio-group>
      </a-form-item>
      <a-form-item v-if="draft.schedule === 'fixed'" label="间隔秒数" extra="10 至 86400 秒，错过多个周期只补一次。" required>
        <a-input-number v-model="draft.interval" :min="10" :max="86400" :precision="0" />
      </a-form-item>
      <template v-else>
        <a-form-item label="生成 Cron">
          <a-select v-model="draft.preset">
            <a-option v-for="(title, key) in presets" :key="key" :value="key">{{ title }}</a-option>
          </a-select>
        </a-form-item>
        <a-form-item v-if="draft.preset !== 'custom'" label="执行时间（UTC）">
          <a-space wrap>
            <a-input-number v-if="draft.preset !== 'hour'" v-model="draft.hour" :min="0" :max="23" :precision="0" aria-label="小时" />
            <span v-if="draft.preset !== 'hour'">时</span>
            <a-input-number v-model="draft.minute" :min="0" :max="59" :precision="0" aria-label="分钟" />分
          </a-space>
        </a-form-item>
        <a-form-item label="Cron 表达式" extra="依次填写秒、分、时、日、月、星期，使用 UTC 时间。" required>
          <a-input v-if="draft.preset === 'custom'" v-model="draft.cron" :max-length="100" />
          <a-input v-else :model-value="cronValue(draft)" readonly />
        </a-form-item>
      </template>
      <a-form-item label="启用任务"><a-switch v-model="draft.enabled" /></a-form-item>
    </a-form>
  </a-drawer>
  <a-drawer :visible="!!details" title="批次详情" :footer="false" width="min(530px, 100vw)" @cancel="details = undefined">
    <a-descriptions v-if="details" bordered :column="1" layout="inline-vertical">
      <a-descriptions-item label="任务名称">{{ details.name }}</a-descriptions-item>
      <a-descriptions-item label="批次标识">{{ details.id }}</a-descriptions-item>
      <a-descriptions-item label="任务标识">{{ details.taskId }}</a-descriptions-item>
      <a-descriptions-item label="内置处理器">{{ handlers[details.handler] }}</a-descriptions-item>
      <a-descriptions-item label="触发方式">{{ triggers[details.trigger] }}</a-descriptions-item>
      <a-descriptions-item label="重试来源">{{ details.retryOf || '—' }}</a-descriptions-item>
      <a-descriptions-item label="执行状态">{{ statuses[details.status] }}</a-descriptions-item>
      <a-descriptions-item label="入队时间">{{ displayTime(details.queuedAt) }}</a-descriptions-item>
      <a-descriptions-item label="计划开始">{{ displayTime(details.runAt) }}</a-descriptions-item>
      <a-descriptions-item label="结束时间">{{ displayTime(details.finishedAt) }}</a-descriptions-item>
      <a-descriptions-item label="结果">{{ details.summary }}</a-descriptions-item>
    </a-descriptions>
  </a-drawer>
</template>

<style scoped>
.caption { font-size: 12px; margin: 16px 0 0; }
</style>
