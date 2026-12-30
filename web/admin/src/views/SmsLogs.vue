<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { useAdmin } from '@/stores/admin'
import type { Snapshot } from '@/api/system'
import {
  describe, download, options, parseReceipts, readUtf8, receiptCsv, receiptSample, statuses, vendors,
  type SmsEntry, type SmsReceipt,
} from './channels'

defineOptions({ name: 'AdminSmsLogs' })
const admin = useAdmin()
const locked = computed(() => admin.busy || admin.stale)
const rows = computed(() => admin.view.smsLogs?.rows ?? [])
const empty = () => ({ term: '', vendor: '', status: '', range: [] as string[] })
const filters = ref(empty())
const queryColumns: ColumnItem<ReturnType<typeof empty>>[] = [
  { field: 'term', label: '搜索日志', type: 'input-search', span: { xs: 24, sm: 12, xl: 5 }, props: { placeholder: '搜索引用编号或尾号' } },
  { field: 'vendor', label: '短信厂商', type: 'select', span: { xs: 12, sm: 6, xl: 4 }, props: { placeholder: '短信厂商', options: options(vendors) } },
  { field: 'status', label: '短信状态', type: 'select', span: { xs: 12, sm: 6, xl: 4 }, props: { placeholder: '短信状态', options: options(statuses) } },
  { field: 'range', label: '事件日期（UTC）', type: 'range-picker', span: { xs: 24, sm: 14, xl: 7 }, props: { valueFormat: 'YYYY-MM-DD' } },
]
const columns = [
  { title: '引用编号', slotName: 'reference', width: 196 },
  { title: '厂商', slotName: 'vendor', width: 110 },
  { title: '脱敏号码', dataIndex: 'recipient', width: 138 },
  { title: '状态', slotName: 'status', width: 100 },
  { title: '失败类型', slotName: 'reason', width: 138 },
  { title: '事件时间（UTC）', slotName: 'event', width: 195 },
  { title: '操作', slotName: 'actions', width: 136 },
]
function matches(row: SmsEntry) {
  const { term, vendor, status, range } = filters.value
  const needle = term.trim().toUpperCase()
  const date = row.eventAt.slice(0, 10)
  return (!vendor || row.provider === vendor) && (!status || row.status === status)
    && (range?.length !== 2 || (date >= range[0] && date <= range[1]))
    && (row.reference.includes(needle) || row.recipient.includes(needle))
}
const visible = computed(() => rows.value.filter(matches).sort((a, b) => b.eventAt.localeCompare(a.eventAt)))
const selected = ref<string[]>([])
const detail = ref<SmsEntry>()
const mode = ref<'import' | 'remove' | 'export' | ''>('')
const removing = ref<SmsEntry[]>([])
const batch = ref<SmsReceipt[]>([])
const error = ref('')
const titles = { import: '导入短信日志', remove: '删除短信日志', export: '导出短信日志' }
const buttons = { import: '确认导入', remove: '确认删除', export: '下载 CSV' }
let serial = 0

function reset() { filters.value = empty() }
function close() {
  serial++
  mode.value = ''
  detail.value = undefined
  batch.value = removing.value = []
  error.value = ''
}
watch(visible, () => { selected.value = [] })
onBeforeUnmount(close)

function select(row: SmsEntry) {
  selected.value = selected.value.includes(row.id)
    ? selected.value.filter(id => id !== row.id) : [...selected.value, row.id]
}
function remove(row?: SmsEntry) {
  removing.value = row ? [row] : visible.value.filter(entry => selected.value.includes(entry.id))
  if (removing.value.length) mode.value = 'remove'
}
async function load(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  const ticket = ++serial
  error.value = ''
  batch.value = []
  if (!file) return
  try {
    const raw = await readUtf8(file, 65536)
    if (serial === ticket) batch.value = parseReceipts(raw)
  } catch {
    if (serial === ticket) error.value = '请核对文件大小、脱敏号码、事件时间及状态，按模板重新选择。'
  }
}
async function submit() {
  if (!mode.value || locked.value) return
  error.value = ''
  if (mode.value === 'export') {
    const ticket = serial
    const revision = admin.view.revision
    // 确认后再次核对当前租户的权限和版本。关闭窗口或登出后不再触发下载。
    const latest = await admin.read<Snapshot>('')
    if (ticket !== serial) return
    if (!latest?.smsLogs || latest.revision !== revision) {
      error.value = '权限或数据已更新，请关闭窗口并刷新后重试。'
      return
    }
    const fresh = latest.smsLogs.rows.filter(matches).sort((a, b) => b.eventAt.localeCompare(a.eventAt))
    if (!fresh.length) return
    download('短信日志.csv', receiptCsv(fresh), 'text/csv;charset=utf-8')
  } else if (mode.value === 'remove') {
    const ids = removing.value.map(row => row.id)
    if (!ids.length || ids.length > 100) return
    const ok = ids.length === 1 ? await admin.write('/smsLogs/' + ids[0], 'DELETE', undefined, '已删除短信日志')
      : await admin.write('/smsLogs', 'POST', { deleteIds: ids }, '已删除选中的短信日志')
    if (!ok) return
  } else {
    if (!batch.value.length || !await admin.write('/smsLogs', 'POST', { rows: batch.value }, '已导入短信日志')) return
    reset()
  }
  close()
}
</script>

<template>
  <section v-if="admin.view.admin && admin.view.smsLogs" class="panel stack">
    <GiForm v-model="filters" search :columns="queryColumns" @reset="reset" />
    <PanelTable :rows="visible" :columns="columns">
      <template #toolbar>
        <a-button type="primary" :disabled="locked || rows.length>=500" @click="mode='import'"><template #icon><icon-upload /></template>导入日志</a-button>
        <a-button :disabled="locked || !visible.length" @click="mode='export'"><template #icon><icon-download /></template>导出 CSV</a-button>
        <a-button status="danger" :disabled="locked || !selected.length" @click="remove()">批量删除{{ selected.length ? '（'+ selected.length +'）' : '' }}</a-button>
        <a-checkbox v-if="visible.length" :model-value="selected.length===Math.min(100,visible.length)" :disabled="locked"
          @change="selected=$event ? visible.slice(0,100).map(r=>r.id) : []">{{ visible.length>100 ? '选择前 100 条' : '选择全部结果' }}</a-checkbox>
      </template>
      <template #reference="{record}">
        <a-checkbox :model-value="selected.includes(record.id)" :disabled="locked || (!selected.includes(record.id) && selected.length>=100)" @change="select(record)">
          {{ record.reference }}
        </a-checkbox>
      </template>
      <template #vendor="{record}">{{ describe(record).厂商 }}</template>
      <template #status="{record}"><a-tag :color="record.status==='FAILED'?'red':record.status==='SENT'?'arcoblue':'green'">{{ describe(record).状态 }}</a-tag></template>
      <template #reason="{record}">{{ describe(record).失败类型 }}</template>
      <template #event="{record}">{{ record.eventAt.slice(0,19).replace('T',' ') }}</template>
      <template #actions="{record}">
        <a-space><a-link @click="detail=record">详情</a-link><a-link :disabled="locked" status="danger" @click="remove(record)">删除</a-link></a-space>
      </template>
    </PanelTable>
    <span class="muted">仅显示手动导入的脱敏记录，服务商回执未经核实。预览短信不会产生发送记录。</span>
    <a-drawer v-if="detail" visible title="短信日志详情" :footer="false" width="min(440px,100vw)" @cancel="detail=undefined">
      <a-descriptions :column="1" bordered>
        <a-descriptions-item v-for="(value,key) in describe(detail)" :key="key" :label="key">{{ value }}</a-descriptions-item>
      </a-descriptions>
    </a-drawer>
    <a-modal v-if="mode" visible :title="titles[mode]" :ok-text="buttons[mode]" :ok-loading="admin.busy"
      :ok-button-props="{disabled:locked || (mode==='import' && !batch.length), status:mode==='remove'?'danger':'normal'}" @ok="submit" @cancel="close">
      <div class="stack">
        <template v-if="mode==='import'">
          <a-alert>使用 UTF-8 JSON，每次 1 至 100 条，最多 64 KiB。请勿填写完整号码、正文、验证码或密钥。</a-alert>
          <a-link @click="download('sms-logs-template.json',JSON.stringify({rows:[receiptSample]},null,2))">下载 JSON 模板</a-link>
          <details>
            <summary>查看字段规范</summary>
            <p>厂商为 ALIYUN 或 TENCENT，引用编号为 SMS- 加 8 位大写字母或数字。号码仅保留 7 个星号与末 4 位。事件时间使用 UTC 整秒。</p>
            <p>SENT 和 DELIVERED 的原因填 NONE。FAILED 的原因填 INVALID_NUMBER、REJECTED、RATE_LIMIT、EXPIRED 或 UNKNOWN。</p>
            <p>每个厂商的同一引用最多一条发送和一条最终回执，尾号须一致，回执时间不能早于发送时间。</p>
          </details>
          <input type="file" aria-label="选择脱敏日志" accept=".json,application/json" @change="load">
          <div v-if="batch.length" role="status" class="preview">
            <strong>将导入 {{ batch.length }} 条记录</strong>
            <p v-for="(row,i) in batch" :key="i">{{ row.reference }} · {{ vendors[row.provider] }} · {{ row.recipient }} · {{ statuses[row.status] }}</p>
          </div>
        </template>
        <p v-else-if="mode==='remove'">确认永久删除{{ removing.length===1 ? '「'+removing[0].reference+'」的这条记录' : '选中的 '+removing.length+' 条记录' }}？</p>
        <p v-else>确认导出当前筛选范围内的 {{ visible.length }} 条脱敏记录？包括所有分页。</p>
        <a-alert v-if="error" type="error">{{ error }}</a-alert>
      </div>
    </a-modal>
  </section>
  <a-result v-else status="403" title="无权访问该页面" />
</template>
<style scoped>
.preview{max-height:240px;overflow:auto;background:var(--color-fill-2);padding:14px;border-radius:6px}
input[type=file]{max-width:100%}
details{color:var(--color-text-2);overflow-wrap:anywhere}
summary{cursor:pointer}
</style>
