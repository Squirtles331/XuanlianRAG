<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProductPage } from '@/config/workbench'
import type { Values } from '@/stores/modules/drafts'
import { estimate, type Calculation } from './calculations'

const props = defineProps<{ page: ProductPage; values: Values; calculation: Calculation }>()
const emit = defineEmits<{ update: [patch: Values] }>()
const diagnostic = computed(() => props.page.kind === 'diagnostic')
const deviceName = ref('')
const connected = ref(false)
type Device = { name: string; connected: boolean }

// 明细随本次登录的草稿保存。手填汇总不能反推设备名称、接入状态或实际批次。
const devices = computed<Device[]>(() => {
  try {
    const rows = JSON.parse(props.values['设备清单'] || '[]')
    return Array.isArray(rows) && rows.every(row => typeof row?.name === 'string' &&
      typeof row.connected === 'boolean') ? rows : []
  } catch { return [] }
})
const duplicate = computed(() => devices.value.some(row => row.name === deviceName.value.trim()))
function deviceTotals(rows: Device[]) {
  return {
    在役设备总数: rows.length ? String(rows.length) : '',
    已接入设备数: rows.length ? String(rows.filter(row => row.connected).length) : '',
  }
}
const deviceMismatch = computed(() => {
  const counts = deviceTotals(devices.value)
  return Object.entries(counts).some(([key, value]) => (props.values[key]?.trim() || '') !== value)
})
function updateDevices(rows: Device[]) {
  emit('update', {
    设备清单: rows.length ? JSON.stringify(rows) : '',
    ...(!deviceMismatch.value ? deviceTotals(rows) : {}),
  })
}
function addDevice() {
  const name = deviceName.value.trim()
  if (!name || duplicate.value) return
  updateDevices([...devices.value, { name, connected: connected.value }])
  deviceName.value = ''
  connected.value = false
}
function toggleDevice(index: number) {
  updateDevices(devices.value.map((row, i) => i === index ? { ...row, connected: !row.connected } : row))
}
const breakdown = computed(() => {
  const valid = Boolean(props.calculation.value)
  const total = Number(props.values['在役设备总数'])
  const online = Number(props.values['已接入设备数'])
  const rows = [
    { label: '已联网', count: online, hint: '已接入采集系统的设备' },
    { label: '待接入', count: total - online, hint: '在役设备总数减去已联网设备' },
    { label: '在役设备', count: total, hint: '本次统计的设备总数' },
    { label: '覆盖率', count: online, hint: valid ? online + ' ÷ ' + total + ' × 100%' : props.calculation.formula },
  ]
  return rows.map(({ label, count, hint }) => ({
    label, hint, percent: valid ? count / total * 100 : undefined,
    result: valid ? (label === '覆盖率' ? props.calculation.value : count + ' 台') : '待计算',
  }))
})

const batches = computed<string[]>(() => {
  try {
    const rows = JSON.parse(props.values['分批数量'] || '[]')
    return Array.isArray(rows) && rows.every(row => typeof row === 'string') ? rows : []
  } catch { return [] }
})
function batchTotal(rows: string[]) {
  if (!rows.length || rows.some(value => !/^[1-9]\d{0,11}$/.test(value))) return ''
  const total = rows.reduce((sum, value) => sum + BigInt(value), 0n)
  return total <= 999999999999n ? total.toString() : ''
}
const sum = computed(() => batchTotal(batches.value))
const batchMismatch = computed(() => (props.values['数量']?.trim() || '') !== sum.value)
function updateBatches(rows: string[]) {
  // 如果用户手动改过汇总，保留原值，等待明确采用新合计。
  emit('update', { 分批数量: JSON.stringify(rows), ...(!batchMismatch.value ? { 数量: batchTotal(rows) } : {}) })
}
function changeBatch(index: number, event: Event) {
  const rows = [...batches.value]
  rows[index] = (event.target as HTMLInputElement).value.trim()
  updateBatches(rows)
}
// 分批小计和表单合计使用同一个按分精算的函数，进度条只展示数量占比。
const amounts = computed(() => batches.value.map(quantity =>
  estimate({ 数量: quantity, 假设单价: props.values['假设单价'] }).value))
</script>

<template>
  <section class="estimate" :aria-label="diagnostic ? '现场核对' : '设备侧预算测算'">
    <template v-if="diagnostic">
      <div v-if="page.slug === 'recalculate'" class="chart">
        <div v-for="row in breakdown" :key="row.label" class="bar">
          <div><b>{{ row.label }}</b><small>{{ row.hint }}</small></div>
          <div class="track"><span v-if="row.percent !== undefined" :style="{ width: row.percent + '%' }"></span></div>
          <b>{{ row.result }}</b>
        </div>
      </div>
      <details :open="page.slug === 'devices'">
        <summary>现场核对{{ page.slug === 'recalculate' ? ' · 设备清单' : '' }}</summary>
        <div class="entry">
          <input v-model="deviceName" aria-label="设备名称" placeholder="设备名称或唯一编号" maxlength="120"
            autocomplete="off" :aria-invalid="duplicate" @keydown.enter.prevent="addDevice">
          <label><input v-model="connected" type="checkbox">已接入</label>
          <button type="button" :disabled="!deviceName.trim() || duplicate" @click="addDevice">添加设备</button>
        </div>
        <p v-if="duplicate" class="notice" role="alert">清单已有同名设备，请核对编号。</p>
        <p v-if="!devices.length" class="muted">可直接填写汇总，也可逐台登记并勾选已接入的设备。</p>
        <div v-else class="device-list">
          <div v-for="(row, index) in devices" :key="row.name" class="device" :class="{ online: row.connected }">
            <label>
              <b>{{ row.name }}</b>
              <span><input type="checkbox" :checked="row.connected" :aria-label="row.name + ' 接入状态'"
                @change="toggleDevice(index)">{{ row.connected ? '接入' : '未接入' }}</span>
            </label>
            <button type="button" class="remove" :aria-label="'移除设备 ' + row.name" @click="updateDevices(devices.filter((_, i) => i !== index))">×</button>
          </div>
        </div>
        <div v-if="devices.length && deviceMismatch" class="notice">
          当前按手填汇总计算。清单共 {{ devices.length }} 台，已接入 {{ deviceTotals(devices).已接入设备数 }} 台。
          <button type="button" @click="emit('update', deviceTotals(devices))">采用清单统计</button>
        </div>
      </details>
    </template>
    <template v-else>
      <div class="chart">
        <div v-for="(quantity, index) in batches" :key="index" class="bar">
          <div>
            <label>第 {{ index + 1 }} 批
              <input :value="quantity" :aria-label="'第 ' + (index + 1) + ' 批数量'" placeholder="台数" inputmode="numeric"
                autocomplete="off" maxlength="12" @input="changeBatch(index, $event)">
            </label>
            <small>{{ amounts[index] ? quantity + ' 台 × ' + values['假设单价'] + ' 元' : '填写数量与假设单价' }}
              <button type="button" class="text-button" :aria-label="'移除第 ' + (index + 1) + ' 批'"
                @click="updateBatches(batches.filter((_, i) => i !== index))">移除</button>
            </small>
          </div>
          <div class="track"><span v-if="sum" :style="{ width: Number(quantity) / Number(sum) * 100 + '%' }"></span></div>
          <b>{{ amounts[index] || '待计算' }}</b>
        </div>
        <div v-if="!batches.length" class="bar">
          <div><b>设备数量</b><small>本次估算涉及的设备</small></div>
          <div class="track"><span v-if="calculation.value"></span></div>
          <b>{{ calculation.value ? values['数量'] + ' 台' : '待填写' }}</b>
        </div>
        <div class="bar subtotal">
          <div><b>设备小计</b><small>{{ calculation.value ? '共 ' + values['数量'] + ' 台 · ' : '' }}不含布线与停机</small></div>
          <div class="track"><span v-if="calculation.value"></span></div>
          <b>{{ calculation.value || '待计算' }}</b>
        </div>
      </div>
      <div class="button-row">
        <button v-if="!batches.length" type="button" @click="updateBatches(['', ''])">按批次输入</button>
        <template v-else>
          <button type="button" @click="updateBatches([...batches, ''])">添加批次</button>
          <button type="button" @click="emit('update', { 分批数量: '' })">移除批次并保留总量</button>
          <span v-if="sum">批次合计 {{ sum }} 台</span>
          <span v-else class="muted">请填写各批次的正整数台数，合计最多 12 位。</span>
        </template>
      </div>
      <div v-if="batches.length && batchMismatch" class="notice">
        当前按手填数量计算。
        <button type="button" :disabled="!sum" @click="emit('update', { 数量: sum })">采用批次合计</button>
      </div>
      <p class="muted">{{ calculation.formula }}。各批次使用同一单价，精确到分。</p>
    </template>
  </section>
</template>

<style scoped>
.estimate { min-width: 0; margin-bottom: 32px; overflow-wrap: anywhere; }
summary { font-size: clamp(18px,.82vw,21px); font-weight: 600; cursor: pointer; }
.chart { border-top: 1px solid light-dark(#e6e6e6,var(--border)); margin-bottom: clamp(26px,2.7vw,70px); }
.bar { display: grid; grid-template-columns: minmax(0,515fr) minmax(0,660fr) minmax(105px,145fr); align-items: center; gap: 14px; min-height: clamp(118px,6.836vw,175px); font-size: clamp(16px,.86vw,22px); border-bottom: 1px solid light-dark(#e6e6e6,var(--border)); padding-block: 16px; }
.bar:first-child { min-height: clamp(118px,7.266vw,186px); }
.bar b { font-weight: 500; }
.bar small { color: var(--muted); font-size: clamp(14px,.704vw,18px); margin-top: clamp(10px,1.13vw,29px); display: block; }
.bar > b { text-align: right; color: var(--ink); font-weight: 600; }
.bar label { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.bar label input { width: 7em; font-size: .9em; }
.track { height: clamp(12px,.704vw,18px); border-radius: 9px; background: light-dark(#e9edf4,var(--soft)); }
.track span { display: block; height: 100%; background: #86a5d1; border-radius: inherit; }
.bar:first-child .track span { background: #228c89; }
.bar:nth-child(2):not(.subtotal) .track span { background: #3575ca; }
.entry,.entry label,.notice,.device span { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.entry { margin-block: 24px; }
.entry > input { flex: 1 1 220px; min-width: 0; }
.estimate input[type=checkbox] { min-height: 0; margin: 0; width: 18px; height: 18px; accent-color: var(--brand); }
.device-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 168px), 1fr)); gap: clamp(14px,1.17vw,30px) clamp(16px,1.36vw,35px); margin-block: 24px; }
.device { position: relative; border-radius: 13px; background: var(--bg); }
.device.online { color: light-dark(#305bc7,var(--brand)); background: light-dark(#eef3ff,var(--accent-bg)); }
.device label { display: grid; align-content: center; text-align: center; gap: 14px; padding: 14px 26px; min-height: 108px; cursor: pointer; }
.device span { justify-content: center; gap: 8px; font-size: .9em; }
.device .remove { position: absolute; right: 2px; top: 2px; width: 32px; min-height: 32px; padding: 0; background: transparent; border: none; }
.notice { background: var(--warning-bg); color: var(--warning); padding: 16px; border-radius: 12px; }
.button-row { align-items: center; gap: 16px; margin-bottom: 24px; }
@media (max-width: 767px) {
  .bar { grid-template-columns: minmax(0,2fr) minmax(0,1fr); gap: 8px; }
  .track { grid-row: 2; grid-column: 1 / -1; }
}
</style>
