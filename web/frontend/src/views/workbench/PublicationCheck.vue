<script setup lang="ts">
import { computed } from 'vue'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'

const props = defineProps<{ page: ProductPage; values: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()
const drafts = useDrafts()
const proofPath = '/workspace/knowledge/proofread'
const proof = computed(() => drafts.entries[proofPath])
const sourceFields = ['原文位置', '原始内容', '校对内容', '校对说明']
const dimensions = [
  { title: '质量检查', unit: '页' },
  { title: '知识片段', unit: '段' },
  { title: '人工校对', unit: '处' },
  { title: '可访问项目', unit: '' },
]
const versions = ['拟发布值', '原值']
const read = (key: string) => props.values[key]?.trim() || ''
function edit(field: string, event: Event) {
  emit('update', { [field]: (event.target as HTMLInputElement).value })
}
function invalid(value: string) {
  return value !== '' && !/^\d{1,15}$/.test(value)
}
function compare(value: string, prior: string, unit: string, numeric: boolean) {
  if (numeric && (invalid(value) || invalid(prior))) return '请填非负整数'
  if (!value || !prior) return '待填写'
  if (!numeric) return value === prior ? '范围文字相同' : '范围有变化'
  if (!unit) return '待补单位'
  const delta = Number(value) - Number(prior)
  return delta === 0 ? '数值相同' : (delta > 0 ? '增加 ' : '减少 ') + Math.abs(delta) + ' ' + unit
}

const rows = computed(() => dimensions.map(({ title, unit }) => {
  const numeric = !!unit
  const [value, prior] = versions.map(column => read(title + column))
  const label = read(title + '单位')
  const result = compare(value, prior, label, numeric)
  const ready = !!(value && prior && (!numeric || (label && !invalid(value) && !invalid(prior))))
  // 核对标记只对应当时的输入和校对记录，切换版本、改值或更换依据后需重新检查。
  const basis = JSON.stringify([
    read('资料版本'), read('原版本'), read('目标知识库'), read('事实依据'),
    proof.value?.edited, value, prior, label, read(title + '备注'),
  ])
  const checked = ready && props.values[title + '核对记录'] === basis
  return { title, numeric, unit, value, prior, label, result, ready, checked, basis }
}))
const checkedCount = computed(() => rows.value.filter(row => row.checked).length)
const changes = computed(() => rows.value.filter(row => row.ready && (row.numeric
  ? Number(row.value) !== Number(row.prior) : row.value !== row.prior)))
const pending = computed(() => rows.value.filter(row => !row.ready).length)
const summary = computed(() => {
  if (pending.value === dimensions.length) return '等待填写对照值'
  return changes.value.length + ' 项有变化' + (pending.value ? '，' + pending.value + ' 项待补充' : '')
})
function toggle(title: string) {
  const row = rows.value.find(item => item.title === title)
  if (row?.ready) emit('update', { [title + '核对记录']: row.checked ? '' : row.basis })
}
const hasProof = computed(() => sourceFields.some(key => proof.value?.values[key]?.trim()))
</script>

<template>
  <div class="operation publication" :aria-label="page.title">
    <header>
      <h2>{{ read('资料版本') || '待核对资料' }}　→　{{ read('目标知识库') || '待指定知识库' }}</h2>
      <p>本次登录草稿　 ·　 已标记核对 {{ checkedCount }} / {{ rows.length }} 项　 ·　 未提交审批</p>
    </header>
    <table aria-label="知识发布申请核对">
      <colgroup><col><col><col><col></colgroup>
      <thead>
        <tr><th scope="col">检查项</th><th scope="col">本次申请</th><th scope="col">原版本</th><th scope="col">结果</th></tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.title">
          <th scope="row">
            <div class="dimension">
              <span>{{ row.title }}</span>
              <input v-if="row.numeric" :aria-label="row.title + '单位'" :value="values[row.title + '单位']"
                :placeholder="'单位（' + row.unit + '）'" maxlength="12" @input="edit(row.title + '单位', $event)">
            </div>
          </th>
          <td v-for="column in versions" :key="column">
            <label>
              <span class="caption">{{ column }}</span>
              <input :aria-label="row.title + column" :value="values[row.title + column]"
                :inputmode="row.numeric ? 'numeric' : 'text'" :maxlength="row.numeric ? 30 : 240"
                :placeholder="row.numeric ? '输入数量' : '填写项目范围'"
                :aria-invalid="row.numeric && invalid(read(row.title + column))"
                @input="edit(row.title + column, $event)">
            </label>
          </td>
          <td>
            <label class="result" :class="{ checked: row.checked }">
              <input type="checkbox" :aria-label="'核对' + row.title" :checked="row.checked" :disabled="!row.ready"
                @change="toggle(row.title)">
              <span>{{ row.result }}</span>
            </label>
          </td>
        </tr>
      </tbody>
    </table>
    <details>
      <summary>查看版本差异　 ·　 {{ summary }}</summary>
      <div class="details">
        <div class="pair">
          <label>原版本<input :value="values['原版本']" maxlength="240" placeholder="填写原版本标识" @input="edit('原版本', $event)"></label>
          <label>目标知识库<input :value="values['目标知识库']" maxlength="240" placeholder="填写拟发布的知识库名称" @input="edit('目标知识库', $event)"></label>
        </div>
        <p>数量按同一单位核对。项目范围仅比较文字，是否扩大权限仍需另行核实。</p>
        <div v-for="row in rows" :key="row.title" class="difference">
          <strong>{{ row.title }}</strong>
          <div>
            <span>{{ row.prior || '未填写' }}　→　{{ row.value || '未填写' }}　{{ row.label }}</span>
            <input :aria-label="row.title + '备注'" :value="values[row.title + '备注']" maxlength="500"
              placeholder="记录差异说明或核对依据" @input="edit(row.title + '备注', $event)">
          </div>
        </div>
      </div>
    </details>
    <details>
      <summary>查看校对记录　 ·　 {{ proof?.values['原文位置'] || (hasProof ? '本次校对草稿' : '暂无校对草稿') }}</summary>
      <div class="details">
        <dl v-if="hasProof">
          <template v-for="field in sourceFields" :key="field">
            <dt>{{ field }}</dt><dd>{{ proof?.values[field] || '未填写' }}</dd>
          </template>
        </dl>
        <p v-else>请先在校对提取结果中核实原文位置和修订说明，并保存草稿。</p>
        <nav aria-label="核查来源">
          <RouterLink :to="proofPath">查看校对提取结果　›</RouterLink>
          <RouterLink to="/workspace/knowledge/chunks">查看切片预览　›</RouterLink>
        </nav>
      </div>
    </details>
  </div>
</template>

<style scoped>
.publication {
  --rule:light-dark(#e6e6e6,var(--border));
  --small:clamp(14px,.665vw,17px);
  --gutter:clamp(10px,.82vw,21px);
  min-width:0;container-type:inline-size;font-size:clamp(15px,.7vw,18px);padding-inline:4px
}
header {border-bottom:1px solid var(--rule);padding-bottom:clamp(19px,1.25vw,32px)}
.workbench .v3-primary .publication h2 {margin:0 0 clamp(16px,.94vw,24px);font-size:clamp(20px,.98vw,25px);color:var(--text)}
p {color:var(--muted);font-size:var(--small);margin:0}
table {width:100%;border-spacing:0;table-layout:fixed;margin:clamp(22px,1.88vw,48px) 0 clamp(28px,2.54vw,65px)}
col:first-child {width:34.25%}
col:nth-child(2) {width:21.48%}
col:nth-child(3) {width:20.93%}
th,td {text-align:left;vertical-align:middle;padding:10px var(--gutter);font-weight:400}
thead th {height:clamp(50px,2.58vw,66px);background:var(--bg);color:var(--muted);font-size:clamp(14px,.625vw,16px)}
thead th:first-child {border-radius:8px 0 0 8px}
thead th:last-child {border-radius:0 8px 8px 0}
tbody :is(td,th) {height:clamp(86px,4.41vw,113px);border-bottom:1px solid var(--rule)}
tbody th {font-weight:500}
input {min-width:0;width:100%;min-height:42px}
table input:not([type=checkbox]) {padding:8px 6px;font-weight:400}
table input:not([aria-invalid=true]):not([type=checkbox]) {border-color:transparent}
table input:not([type=checkbox]):is(:hover,:focus-visible,:placeholder-shown) {border-color:var(--rule)}
table input[aria-invalid=true] {border-color:var(--error)}
.caption {display:none}
.dimension,.result,nav {display:flex;align-items:center;flex-wrap:wrap;gap:12px}
.dimension input {width:clamp(86px,4.2vw,108px);font-size:var(--small)}
.result {flex-wrap:nowrap}
.result input {flex:none;min-height:0;width:18px;height:18px;margin:0;accent-color:var(--success)}
.result input:not(:disabled),.result:has(input:not(:disabled)) {cursor:pointer}
.result:has(input:disabled) {color:var(--muted)}
.checked {color:var(--success)}
details + details {margin-top:clamp(14px,.9vw,23px)}
summary {display:flex;justify-content:space-between;align-items:center;gap:12px;list-style:none;cursor:pointer;min-height:clamp(46px,2.27vw,58px);background:var(--bg);font-size:var(--small);padding:12px var(--gutter);border-radius:10px}
summary::-webkit-details-marker {display:none}
summary::after {content:'›';display:block;font-size:20px;color:var(--muted)}
details[open] summary::after {transform:rotate(90deg)}
.details {padding:var(--gutter)}
.details p {margin:18px 0}
.pair,.difference,dl {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}
.difference,dl {grid-template-columns:minmax(90px,22%) minmax(0,1fr)}
.difference {padding:18px 0;border-top:1px solid var(--rule)}
.details input {margin-top:10px;display:block}
dt {color:var(--muted)}
dd {margin:0;white-space:pre-wrap}
nav {padding:12px 0}
@container(max-width:880px) {
  :is(th,td) {padding-inline:8px}
  .dimension {gap:6px}
}
@container(max-width:690px) {
  table,tbody,tr,th,td,.caption {display:block}
  colgroup,thead {display:none}
  tbody tr {padding-block:16px;border-top:1px solid var(--rule)}
  tbody :is(th,td) {height:auto;padding:8px 0;border:none}
  .dimension {justify-content:space-between}
  .caption {color:var(--muted);margin-bottom:6px;font-size:var(--small)}
  .pair,.difference,dl {grid-template-columns:minmax(0,1fr);gap:10px}
}
</style>
