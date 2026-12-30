<script setup lang="ts">
defineOptions({ name: 'AdminMonitor' })
import { computed, ref, shallowRef } from 'vue'
import { useAdmin } from '@/stores/admin'
import type { EventLog, Online } from '@/api/system'
import { localDay, localTime, resources, logDetails, asCsv } from './monitor'

defineProps<{page:string}>()
const admin = useAdmin()
const tab = ref('login')
const needle = ref('')
const result = ref('')
const resource = ref('')
const range = ref<string[]>([])
const detail = shallowRef<EventLog>()
function reset() {
  needle.value = result.value = resource.value = ''
  range.value = []
}
const matches = (value:string) => value.toLowerCase().includes(needle.value.trim().toLowerCase())
const logs = computed(() => admin.view.monitor.logs.filter(row => {
  if (['login','logout'].includes(row.resource) !== (tab.value==='login')) return false
  if (result.value && (row.decision==='OK') !== (result.value==='success')) return false
  if (resource.value && row.resource!==resource.value) return false
  if (range.value?.length===2 && (localDay(row.time)<range.value[0] || localDay(row.time)>range.value[1])) return false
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
const onlineCols = [
  { title:'用户别名',dataIndex:'actor',width:185 },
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
    <div class="toolbar">
      <a-input-search v-model="needle" :style="{width:'248px'}" allow-clear :placeholder="page==='online'?'搜索用户别名':'用户别名、追踪号、结果码'"/>
      <template v-if="page==='logs'">
        <a-select v-model="result" allow-clear placeholder="操作结果" :style="{width:'122px'}">
          <a-option value="success">成功</a-option><a-option value="error">失败</a-option>
        </a-select>
        <a-select v-if="tab==='actions'" v-model="resource" :style="{width:'145px'}" allow-clear placeholder="操作模块">
          <a-option v-for="(label,key) in resources" :key="key" :value="key">{{ label }}</a-option>
        </a-select>
        <a-range-picker v-model="range" value-format="YYYY-MM-DD" :style="{width:'264px'}" />
      </template>
      <a-button @click="reset"><template #icon><icon-refresh/></template>重置</a-button>
    </div>
    <PanelTable v-if="page==='online'" :columns="onlineCols" :rows="online" row-key="publicId">
      <template #toolbar><span class="muted">同一用户的不同会话使用相同别名</span></template>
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
    <a-drawer :visible="!!detail" :width="450" title="日志详情" :footer="false" @cancel="detail=undefined">
      <a-descriptions v-if="detail" :column="1" bordered>
        <a-descriptions-item v-for="(value,key) in logDetails(detail)" :key="key" :label="key">{{ value }}</a-descriptions-item>
      </a-descriptions>
    </a-drawer>
  </section>
</template>
