<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import DraftFields from './DraftFields.vue'
import EstimatePanel from './EstimatePanel.vue'
import { coverage, estimate } from './calculations'

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const workspace = useWorkspace()
const devices = props.page.slug === 'devices'
const budget = props.page.kind === 'budget'
const saved = computed(() => drafts.entries[props.page.path]?.values)
// 复算从现场核对草稿取初值，独立编辑和保存，不能反向覆盖现场记录。
const inherited = props.page.slug === 'recalculate' ? drafts.entries['/workspace/diagnostics/devices']?.values : undefined
const values = reactive<Values>({ ...(saved.value ?? inherited) })
const calculation = computed(() => budget ? estimate(values) : coverage(values))
const total = computed(() => Number(values['在役设备总数']))
const online = computed(() => Number(values['已接入设备数']))
const notice = ref('')
const error = ref('')
const revision = ref(0)
const changed = computed(() => [...new Set([...Object.keys(values), ...Object.keys(saved.value ?? {})])]
  .some(key => (values[key] || '') !== (saved.value?.[key] || '')))
const follow = devices ? ['复算指标', '/workspace/diagnostics/recalculate']
  : budget ? ['查看风险', '/workspace/planning/risks'] : ['填写问题清单', '/workspace/diagnostics/issues']
function clearNotice() {
  notice.value = ''
  error.value = ''
}
function update(patch: Values) {
  Object.assign(values, patch)
  clearNotice()
}
function save() {
  clearNotice()
  if (!workspace.authenticated || workspace.accessBlocked) return
  if (!props.page.fields.some(key => values[key]?.trim())) {
    error.value = '请先填写草稿内容。'
    return
  }
  if (!calculation.value.value) {
    error.value = calculation.value.message
    return
  }
  drafts.save(props.page.path, values)
  notice.value = '草稿已保留在本次登录中，未写入项目。'
}
function discard() {
  if (!window.confirm('清空本页草稿和未保存内容？')) return
  drafts.discard(props.page.path)
  for (const key of Object.keys(values)) delete values[key]
  revision.value++
  clearNotice()
}
onBeforeRouteLeave(() => !workspace.authenticated || workspace.accessBlocked || !changed.value ||
  window.confirm('有尚未保存的更改，离开后将丢失。继续离开？'))
</script>

<template>
  <form class="v3-split bench-form" :class="{ devices }" @submit.prevent="save" @input="clearNotice">
    <section class="v3-primary">
      <h2>{{ devices ? '在役设备中，有多少台接入了采集系统？' : budget ? '设备侧预算测算' : '设备联网覆盖率复算' }}</h2>
      <p class="subtitle">{{ devices ? '指标类别　设备联网　　·　　单位　台' : budget
        ? '仅估算采集模块费用。未报价的项目不计入小计。' : '分子为已联网设备，分母为在役设备，结果保留一位小数。' }}</p>
      <DraftFields v-if="devices" class="counts" :fields="page.fields.slice(0, 2)" :values="values" @update="update" />
      <EstimatePanel :key="revision" :page="page" :values="values" :calculation="calculation" @update="update" />
      <template v-if="devices">
        <DraftFields class="source" :fields="page.fields.slice(2)" :values="values" @update="update" />
        <div class="bottom">
          <RouterLink class="button" to="/workspace/diagnostics/scope">填报范围</RouterLink>
          <button type="submit" class="primary">保存草稿</button>
        </div>
      </template>
    </section>
    <aside class="v3-inspector">
      <h2>{{ devices ? '覆盖率候选' : budget ? '调整假设' : '复算条件' }}</h2>
      <DraftFields v-if="!devices" class="assumptions" :fields="[...page.fields]" :values="values" @update="update" />
      <div class="calculation" aria-live="polite">
        <span v-if="!devices">{{ budget ? '设备侧估算' : '当前结果' }}</span>
        <strong>{{ calculation.value ?? '待计算' }}</strong>
        <template v-if="devices">
          <div class="meter"><span v-if="calculation.value" :style="{ width: calculation.value }"></span></div>
          <p>{{ calculation.value ? online + ' ÷ ' + total + ' × 100%' : calculation.formula }}　·　保留一位小数</p>
        </template>
      </div>
      <div v-if="devices" class="findings">
        <h3>发现的问题</h3>
        <p v-if="!calculation.value">{{ calculation.message }}</p>
        <p v-else-if="total > online">仍有 {{ total - online }} 台设备未接入。请核对这些设备的接口条件。</p>
        <p v-else>根据本次填写的数量，在役设备均已接入。请核对采集记录。</p>
      </div>
      <div class="messages">
        <p v-if="error" class="bench-danger" role="alert">{{ error }}</p>
        <p v-else-if="notice" class="bench-success" role="status">{{ notice }}</p>
        <div v-else class="note" :class="devices || budget ? 'warning' : 'info'">
          <b v-if="devices">尚无获批的等级判定方法</b>
          <p v-if="!devices && !calculation.value">{{ calculation.message }}</p>
          {{ budget ? '布线和停机费用未知，不能将设备侧估算作为完整预算。' : '覆盖率只说明联网情况。没有适用的获批方法时不换算诊断等级。' }}
        </div>
      </div>
      <div class="actions">
        <button type="button" :disabled="!saved && !changed" @click="discard">清空</button>
        <RouterLink v-if="saved && !changed" class="button follow-link" :class="{ primary: devices }" :to="follow[1]">{{ follow[0] }}　→</RouterLink>
        <RouterLink v-else-if="devices" class="button primary" to="/workspace/diagnostics/issues">查看问题清单</RouterLink>
        <button v-if="!devices" type="submit" class="primary">保存草稿</button>
      </div>
    </aside>
  </form>
</template>

<style scoped>
.bench-form { --pad: clamp(22px,2.15vw,55px); --rule: 1px solid light-dark(#e6e6e6,var(--border)); }
.v3-primary { padding-top: clamp(24px,2.27vw,58px); }
.bench-form .v3-primary h2 { margin-bottom: clamp(16px,1.094vw,28px); }
.subtitle { color: var(--muted); margin-bottom: clamp(26px,2.774vw,71px); }
.bench-form .v3-inspector { display: flex; flex-direction: column; padding-block: var(--page-gutter); }
.bench-form .v3-inspector h2 { font-size: clamp(21px,1.133vw,29px); padding-bottom: clamp(16px,1.465vw,37.5px); border-bottom: var(--rule); margin-bottom: clamp(20px,1.76vw,45px); }
.bench-form .assumptions { gap: 0; }
.bench-form .assumptions :deep(label),.calculation { font-size: clamp(15px,.704vw,18px); color: var(--muted); font-weight: 400; min-height: clamp(106px,5.78vw,148px); }
.bench-form .assumptions :deep(:is(input,textarea)),.bench-form .counts :deep(input),.bench-form .source :deep(textarea) {
  margin-top: 15px; font-size: 1.11em; color: var(--text); padding: 12px 18px; min-height: 0; height: clamp(46px,2.46vw,63px);
}
.bench-form .assumptions :deep(textarea) { margin-bottom: 14px; }
.calculation strong { display: block; color: var(--text); margin-top: 14px; font-size: clamp(18px,.86vw,22px); font-weight: 500; }
.messages { margin-top: auto; }
.messages > * { padding: clamp(16px,.938vw,24px); border-radius: 12px; min-height: clamp(95px,5.94vw,152px); margin: 0; font-size: clamp(15px,.742vw,19px); }
.actions,.bottom { display: flex; align-items: center; gap: clamp(12px,.78vw,20px); flex-wrap: wrap; }
.actions { border-top: var(--rule); padding-top: var(--pad); margin-top: var(--pad); }
.actions > * { min-width: 0; flex: 1 1 100px; min-height: clamp(44px,2.42vw,62px); font-size: clamp(15px,.704vw,18px); }
.actions .primary { flex-grow: 1.44; }
.devices .v3-primary { display: flex; flex-direction: column; padding: clamp(22px,4.1vw,105px) clamp(16px,4.49vw,115px); font-size: clamp(15px,.665vw,17px); }
@media (min-width: 1800px) {
  .devices .v3-primary { padding-right: min(6.02vw,154px); }
}
.devices .v3-primary h2 { font-size: clamp(21px,1.094vw,28px); color: var(--text); margin-bottom: clamp(18px,1.33vw,34px); }
.devices .subtitle { margin-bottom: clamp(24px,3.086vw,79px); }
.devices .counts { grid-template-columns: repeat(2,minmax(0,1fr)); gap: clamp(18px,2.188vw,56px); margin-bottom: clamp(32px,3.75vw,96px); }
.devices .counts :deep(label) { color: var(--muted); font-weight: 400; font-size: clamp(15px,.625vw,16px); }
.devices .counts :deep(input),.devices .source :deep(textarea) { height: clamp(46px,2.266vw,58px); }
.devices .source { margin-top: auto; }
.devices .source :deep(textarea) { background: var(--bg); font-size: 1em; }
.bottom { justify-content: space-between; margin-top: clamp(22px,2.813vw,72px); }
.bottom > * { min-width: min(100%,172px); }
.bottom button { min-width: min(100%,216px); }
.devices .v3-inspector { padding: clamp(24px,2.7vw,69px) clamp(16px,2.656vw,68px) clamp(22px,4.06vw,104px); }
.devices .v3-inspector h2 { font-size: clamp(20px,.938vw,24px); border: 0; color: var(--text); padding-bottom: 0; margin-bottom: clamp(26px,3.203vw,82px); }
.devices .calculation strong { margin: 0; font-size: clamp(32px,1.875vw,48px); font-weight: 700; color: light-dark(#305bc7,var(--brand)); }
.meter { height: 15px; background: light-dark(#e0e4ed,var(--soft)); margin: clamp(18px,1.68vw,43px) 0 clamp(20px,1.953vw,50px); border-radius: 7px; }
.meter span { display: block; height: 100%; background: light-dark(#305bc7,var(--brand)); border-radius: inherit; }
.findings { border-top: var(--rule); margin: clamp(26px,3.1vw,80px) 0; padding-top: clamp(24px,2.54vw,65px); font-size: clamp(16px,.742vw,19px); }
.findings h3 { margin-bottom: clamp(20px,1.72vw,44px); }
.devices .messages > * { min-height: clamp(95px,4.61vw,118px); font-size: clamp(15px,.625vw,16px); }
.devices .note b { display: block; margin-bottom: 10px; }
.devices .actions { border: 0; padding-top: 0; margin-top: clamp(24px,3.28vw,84px); }
.devices .actions > * { min-height: clamp(44px,2.15vw,55px); }
@media (max-width: 767px) {
  .devices .counts { grid-template-columns: minmax(0,1fr); }
  .bottom > * { flex-grow: 1; }
  .bench-form .v3-inspector { padding: 24px 16px; }
}
</style>
