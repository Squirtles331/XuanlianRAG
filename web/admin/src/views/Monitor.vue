<script setup lang="ts">
defineOptions({ name: 'AdminMonitor' })
import { computed, ref, shallowRef } from 'vue'
import { useAdmin } from '@/stores/admin'
import type { EventLog, Online } from '@/api/system'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { localDay, localTime, resources, logDetails, asCsv } from './monitor'

const props = defineProps<{page:string}>()
const admin = useAdmin()
const tab = ref('login')
const emptyFilters = () => ({ needle: '', result: '', resource: '', range: [] as string[] })
type Filters = ReturnType<typeof emptyFilters>
const filters = ref(emptyFilters())
const modules = Object.entries(resources).map(([value, label]) => ({ value, label }))
const queryColumns = computed<ColumnItem<Filters>[]>(() => {
  const online = props.page === 'online'
  const placeholder = online ? '搜索用户别名' : '用户别名、追踪号、结果码'
  return [
    { field: 'needle', label: placeholder, type: 'input-search', span: { xs: 24, sm: 12, xl: 6 }, props: { placeholder } },
    {
      field: 'result', label: '操作结果', type: 'select', show: !online, span: { xs: 12, sm: 6, xl: 4 },
      props: { placeholder: '操作结果', options: [{ value: 'success', label: '成功' }, { value: 'error', label: '失败' }] },
    },
    {
      field: 'resource', label: '操作模块', type: 'select', show: !online && tab.value === 'actions',
      span: { xs: 12, sm: 6, xl: 4 }, props: { placeholder: '操作模块', options: modules },
    },
    {
      field: 'range', label: '日志日期', type: 'range-picker', show: !online,
      span: { xs: 24, sm: 14, xl: 7 }, props: { valueFormat: 'YYYY-MM-DD' },
    },
  ]
})
const detail = shallowRef<EventLog>()
function reset() {
  filters.value = emptyFilters()
}
const needle = computed(() => filters.value.needle.trim().toLowerCase())
const matches = (value:string) => value.toLowerCase().includes(needle.value)
const logs = computed(() => admin.view.monitor.logs.filter(row => {
  const { result, resource, range } = filters.value
  if (['login','logout'].includes(row.resource) !== (tab.value==='login')) return false
  if (result && (row.decision==='OK') !== (result==='success')) return false
  if (resource && row.resource!==resource) return false
  if (range?.length===2 && (localDay(row.time)<range[0] || localDay(row.time)>range[1])) return false
  return [row.actor,row.traceId || '',row.decision].some(matches)
}).map((row,key)=>({...row,key})))
const online = computed(() => admin.view.monitor.sessions.filter(row=>matches(row.actor)))
function download() {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([asCsv(logs.value)],{type:'text/csv;charset=utf-8'}))
  link.download = tab.value==='login'?'登录日志.csv':'操作日志.csv'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}
async function disconnect(row: Online) {
  if (!row.current) await admin.write('/online/'+row.publicId,'DELETE',undefined,'会话已下线')
}
const clientLabels: Record<string,string> = { web: 'Web 浏览器', mobile: '移动端', terminal: '终端' }
const onlineCols = [
  { title:'用户别名',dataIndex:'actor',width:185 },
  { title:'客户端',slotName:'client',width:120 },
  ...['登录时间','最近活跃','过期时间'].map((title,i)=>({ title,slotName:['loginAt','lastActiveAt','expiresAt'][i],width:195 })),
  { title:'操作',slotName:'action',width:120 },
]
const logCols = [
  { title:'用户别名',dataIndex:'actor',width:174 },{ title:'时间',slotName:'time',width:192 },
  { title:'模块',slotName:'resource',width:125 },{ title:'请求',dataIndex:'method',width:96 },
  { title:'结果',slotName:'decision',width:90 },{ title:'耗时 (ms)',dataIndex:'elapsedMs',width:115 },
  { title:'操作',slotName:'detail',width:95 },
]
</script>
<template>
  <section v-if="admin.view.admin" class="panel stack">
    <div v-if="page==='online'" class="toolbar">
      <h2 class="panel-title">在线用户</h2><a-tag color="green">{{ online.length }} 个会话</a-tag>
    </div>
    <a-tabs v-else v-model:active-key="tab" @change="reset">
      <a-tab-pane key="login" title="登录日志"/><a-tab-pane key="actions" title="操作日志"/>
    </a-tabs>
    <GiForm v-model="filters" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 6, xl: 3 } }" @reset="reset" />
    <PanelTable v-if="page==='online'" :columns="onlineCols" :rows="online" row-key="publicId">
      <template #toolbar><span class="muted">同一用户的不同会话使用相同别名</span></template>
      <template #client="{record}">{{ clientLabels[record.client] || '未知' }}</template>
      <template v-for="field in ['loginAt','lastActiveAt','expiresAt']" :key="field" #[field]="{record}">{{ localTime(record[field]) }}</template>
      <template #action="{record}">
        <a-tag v-if="record.current" color="arcoblue">当前会话</a-tag>
        <a-popconfirm v-else content="该用户将失去本次登录状态，确认强制下线？" type="warning" @ok="disconnect(record)">
          <a-link status="danger" :disabled="admin.busy || admin.stale">强制下线</a-link>
        </a-popconfirm>
      </template>
    </PanelTable>
    <PanelTable v-else :rows="logs" row-key="key" :columns="logCols">
      <template #toolbar><a-button type="primary" :disabled="!logs.length || admin.stale" @click="download"><template #icon><icon-download/></template>导出 CSV</a-button><span class="muted">本次运行最近 500 条记录</span></template>
      <template #time="{record}">{{ localTime(record.time) }}</template>
      <template #resource="{record}">{{ resources[record.resource] || '其他' }}</template>
      <template #decision="{record}"><a-tag :color="record.decision==='OK'?'green':'red'">{{ record.decision==='OK'?'成功':'失败' }}</a-tag></template>
      <template #detail="{record}"><a-link @click="detail=record">详情</a-link></template>
    </PanelTable>
    <a-drawer :visible="!!detail" width="min(450px, 100vw)" title="日志详情" :footer="false" @cancel="detail=undefined">
      <a-descriptions v-if="detail" :column="1" bordered>
        <a-descriptions-item v-for="(value,key) in logDetails(detail)" :key="key" :label="key">{{ value }}</a-descriptions-item>
      </a-descriptions>
    </a-drawer>
  </section>
</template>
