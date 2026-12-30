<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { Message, type TableColumnData } from '@arco-design/web-vue'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import type { Snapshot } from '@/api/system'
import GiCellTag from '@/components/GiCell/GiCellTag.vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { useAdmin } from '@/stores/admin'
import { csvLogs, describeLog, download, filterLogs, reasons, statuses, vendors, type LogEntry, type LogFilters } from './model'
import ImportDialog from './ImportDialog.vue'

const admin = useAdmin()
const locked = computed(() => admin.busy || admin.stale)
const entries = computed(() => admin.view.smsLogs?.rows ?? [])
const filters = ref<LogFilters>({ keyword: '' })
const selected = ref<string[]>([])
const statusOptions = [
  { label: statuses.SENT, value: 'SENT', extra: 'primary' },
  { label: statuses.DELIVERED, value: 'DELIVERED', extra: 'success' },
  { label: statuses.FAILED, value: 'FAILED', extra: 'error' },
] as const
const queryColumns: ColumnItem<typeof filters.value>[] = [
  { field: 'keyword', type: 'input', label: '引用编号或号码尾号', span: { xs: 24, sm: 12, xl: 5 },
    props: { placeholder: '引用编号或号码尾号' }, slots: { prefix: IconSearch } },
  { field: 'vendor', type: 'select', label: '短信厂商', span: { xs: 12, sm: 6, xl: 4 },
    props: { options: Object.entries(vendors).map(([value, label]) => ({ value, label })) } },
  { field: 'state', type: 'select', label: '发送状态', span: { xs: 12, sm: 6, xl: 4 },
    props: { options: [...statusOptions] } },
  { field: 'start', label: '事件开始日期', span: { xs: 12, sm: 9, xl: 4 } },
  { field: 'end', label: '事件结束日期', span: { xs: 12, sm: 9, xl: 4 } },
]
const columns: TableColumnData[] = [
  { title: '引用编号', dataIndex: 'reference', slotName: 'identity', width: 170 },
  { title: '脱敏号码', dataIndex: 'recipient', width: 140 },
  { title: '发送状态', dataIndex: 'status', slotName: 'state', width: 116 },
  { title: '失败类型', dataIndex: 'reason', slotName: 'reason', width: 150 },
  { title: '事件时间（UTC）', dataIndex: 'eventAt', slotName: 'time', width: 195 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', fixed: 'right', width: 120 },
]
const filtered = computed(() => filterLogs(entries.value, filters.value))
watch(filtered, () => { selected.value = [] })
const details = ref<LogEntry>()
const importing = ref(false)
const pending = shallowRef<{ exporting: boolean; rows: LogEntry[]; revision: number }>()
function confirm(exporting: boolean, single?: LogEntry) {
  const rows = exporting ? filtered.value : single ? [single] : filtered.value.filter(row => selected.value.includes(row.id))
  if (rows.length) pending.value = { exporting, rows, revision: admin.view.revision }
}
onBeforeUnmount(() => { pending.value = undefined })

async function submit() {
  const job = pending.value
  if (locked.value || !job) return
  const { rows, revision } = job
  if (admin.view.revision !== revision) return Message.warning('数据已更新，请重新选择日志')
  if (job.exporting) {
    // 下载前再次检查空间授权和快照版本。离开页面或取消时，丢弃延迟返回的数据。
    const fresh = await admin.read<Snapshot>('')
    if (!fresh || pending.value !== job) return
    if (!fresh.admin || !fresh.channels?.sms || !fresh.smsLogs || fresh.revision !== revision
      || fresh.tenant?.id !== admin.view.tenant?.id) return Message.warning('权限或数据已更新，请关闭并刷新页面')
    const visible = new Map(fresh.smsLogs.rows.map(row => [row.id, row]))
    const safe = rows.map(row => visible.get(row.id)).filter((row): row is LogEntry => !!row)
    if (safe.length !== rows.length) return Message.warning('日志已变更，请重新筛选')
    download('短信日志.csv', csvLogs(safe))
  } else {
    const ok = rows.length === 1
      ? await admin.write('/smsLogs/' + rows[0].id, 'DELETE', undefined, '已删除短信日志')
      : await admin.write('/smsLogs', 'POST', { deleteIds: rows.map(row => row.id) }, '已删除选中的短信日志')
    if (!ok) return
  }
  pending.value = undefined
}
</script>

<template>
  <GiForm v-model="filters" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 5, xl: 3 } }"
    @reset="filters = { keyword: '' }">
    <template #start>
      <a-date-picker v-model="filters.start" value-format="YYYY-MM-DD" placeholder="开始日期" aria-label="事件开始日期" allow-clear />
    </template>
    <template #end>
      <a-date-picker v-model="filters.end" value-format="YYYY-MM-DD" placeholder="结束日期" aria-label="事件结束日期" allow-clear />
    </template>
  </GiForm>
  <a-alert v-if="filters.start && filters.end && filters.start > filters.end" type="warning">结束日期不能早于开始日期。</a-alert>
  <PanelTable :rows="filtered" :columns="columns" :row-selection="{ type: 'checkbox', onlyCurrent: true, showCheckedAll: true }"
    :selected-keys="selected" @selection-change="selected = $event" @page-change="selected = []" @page-size-change="selected = []">
    <template #toolbar>
      <a-button type="primary" :disabled="locked || entries.length >= 500" @click="importing = true">
        <template #icon><icon-upload /></template>导入日志
      </a-button>
      <a-button :disabled="locked || !filtered.length" @click="confirm(true)">
        <template #icon><icon-download /></template>导出
      </a-button>
      <a-button status="danger" :disabled="locked || !selected.length" @click="confirm(false)">
        <template #icon><icon-delete /></template>批量删除{{ selected.length ? ' (' + selected.length + ')' : '' }}
      </a-button>
    </template>
    <template #identity="{ record }">
      <a-link @click="details = record">{{ record.reference }}</a-link>
      <div class="channel-meta">{{ vendors[record.provider as LogEntry['provider']] }}</div>
    </template>
    <template #state="{ record }"><GiCellTag :dict="statusOptions" :value="record.status" /></template>
    <template #reason="{ record }">{{ reasons[record.reason as LogEntry['reason']] }}</template>
    <template #time="{ record }">{{ record.eventAt.slice(0, 19).replace('T', ' ') }}</template>
    <template #actions="{ record }">
      <div class="channel-actions">
        <a-link @click="details = record">详情</a-link>
        <a-link status="danger" :disabled="locked" @click="confirm(false, record)">删除</a-link>
      </div>
    </template>
  </PanelTable>
  <div class="channel-meta">仅展示手动导入的脱敏记录，预览短信不会生成日志。已保存 {{ entries.length }} / 500 条。</div>

  <ImportDialog v-if="importing" kind="smsLogs" @close="importing = false" @imported="filters = { keyword: '' }" />
  <a-drawer v-if="details" visible title="短信日志详情" :width="450" :footer="false" @cancel="details = undefined">
    <a-descriptions :column="1" bordered>
      <a-descriptions-item v-for="(value, key) in describeLog(details)" :key="key" :label="key">{{ value }}</a-descriptions-item>
    </a-descriptions>
    <a-alert class="source-note">记录由管理员手动导入，系统未向厂商核验回执。</a-alert>
  </a-drawer>
  <a-modal v-if="pending" visible :title="pending.exporting ? '导出短信日志' : '删除短信日志'"
    :ok-text="pending.exporting ? '下载 CSV' : '确认删除'" :ok-loading="admin.busy"
    :ok-button-props="{ disabled: admin.stale, status: pending.exporting ? 'normal' : 'danger' }"
    @ok="submit" @cancel="pending = undefined">
    <template v-if="pending.exporting">导出当前筛选范围内全部 {{ pending.rows.length }} 条脱敏记录，包含其他分页。</template>
    <template v-else>确认删除{{ pending.rows.length === 1 ? '「' + pending.rows[0].reference + '」' : '所选的 ' + pending.rows.length + ' 条记录' }}？删除后无法恢复。</template>
  </a-modal>
</template>

<style scoped>
.source-note { margin-top: 16px; }
</style>
