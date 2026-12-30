<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'

const props = defineProps<{ page: ProductPage; values: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()
const drafts = useDrafts()
const configure = computed(() => props.page.slug === 'configure')
const section = ref('基础配置')
const groups: Record<string,string[]> = {
  基础配置:['助手名称','适用场景','模型连接','回答要求','知识库','检索条数','记忆范围','工具'],
  提示词:['角色说明','回答要求','输入要求'],
  知识与工具:['知识库','检索条数','记忆范围','工具','使用条件'],
  发布权限:['拟发布项目','拟使用角色','权限说明'],
}
const registered = computed(() => drafts.entries['/workspace/agents/create']?.values)
const settings = computed(() => drafts.entries['/workspace/agents/configure']?.values)
const long = ['角色说明','回答要求','输入要求','使用条件','权限说明']
const sample = ref('')
const metrics = ['回答有依据','引用位置正确','拒答符合预期']
const versions = ['对照','候选']
const selected = ref(0)
const metric = computed(() => metrics[selected.value])
const details = ['样例问题','预期引用','实际引用','差异']
function update(name: string, event: Event) {
  emit('update', { [name]:(event.target as HTMLInputElement).value })
}
function fillFromRegistration() {
  const patch: Values = {}
  for (const key of ['助手名称','知识库','输入要求','记忆范围','工具']) {
    const value = registered.value?.[key]
    if (value && !props.values[key]?.trim()) patch[key] = value
  }
  emit('update',patch)
}
function clearSample() {
  if (props.values.试问问题?.trim() && !window.confirm('清空本次试问样例？')) return
  sample.value = ''
  emit('update',{ 试问问题:'' })
}
// 只接收同一评测集的手工计数，空白、无效值和实际零条必须分别处理。
function numberOf(key: string) {
  const raw = props.values[key]?.trim()
  return raw && /^\d{1,7}$/.test(raw) ? Number(raw) : undefined
}
const total = computed(() => numberOf('样例总数'))
function ratio(key: string) {
  const n = numberOf(key)
  return total.value && n !== undefined && n <= total.value ? n / total.value : undefined
}
function change(label: string) {
  const before = numberOf('对照' + label)
  const after = numberOf('候选' + label)
  return !total.value || before === undefined || after === undefined || before > total.value || after > total.value
    ? undefined : after - before
}
const invalid = computed(() => {
  if (props.values.样例总数 && !total.value) return '样例总数应为正整数。'
  if (metrics.some(label => versions.some(v => props.values[v + label] && ratio(v + label) === undefined))) {
    return '请先填写样例总数，各项符合条数需为不超过总数的非负整数。'
  }
  return ''
})
const decline = computed(() => metrics.filter(item => (change(item) ?? 0) < 0))
const failed = computed(() => {
  const passed = numberOf('候选' + metric.value)
  if (!total.value || passed === undefined || passed > total.value) return undefined
  return total.value - passed
})
</script>

<template>
  <template v-if="configure">
    <section class="v3-primary studio">
      <div role="group" class="studio-tabs" aria-label="助手配置">
        <button v-for="(_,name) in groups" :key="name" type="button" :aria-pressed="section === name" @click="section = name">{{ name }}</button>
      </div>
      <div class="studio-fields">
        <label v-for="field in groups[section]" :key="field" :class="{ wide:long.includes(field) || field === '模型连接' }">
          {{ field }}
          <textarea v-if="long.includes(field)" rows="6" maxlength="2000" :placeholder="'请填写' + field"
            :value="values[field]" @input="update(field,$event)"></textarea>
          <input v-else-if="field === '检索条数'" type="number" min="1" max="20" step="1" placeholder="1 至 20" :value="values[field]" @input="update(field,$event)">
          <input v-else maxlength="240" autocomplete="off" :value="values[field]" @input="update(field,$event)"
            :placeholder="field === '模型连接' ? '仅填连接名称，请勿输入密钥' : '请填写' + field">
        </label>
      </div>
      <p class="bench-note">仅保存拟用配置。模型连接、工具和资料权限需另行核实。</p>
      <button v-if="registered" type="button" @click="fillFromRegistration">从注册草稿补充空白项</button>
    </section>
    <aside class="v3-inspector trial">
      <header><h2>隔离试问</h2><button type="button" @click="clearSample">清空样例</button></header>
      <p>仅预览本次试问草稿，不调用模型或写入正式会话。</p>
      <p class="trial-question" aria-live="polite">{{ sample || '输入模拟问题后，可在这里核对问题与助手配置。' }}</p>
      <h3><img src="@/assets/v3/logo.svg" width="24" height="24" alt="">{{ values.助手名称 || '未命名助手' }}　·　配置草稿</h3>
      <div class="trial-requirement">{{ values.回答要求 || '暂未填写回答要求。请说明如何使用证据，以及在资料不足时应如何处理。' }}</div>
      <p class="trial-scope">知识库　/　{{ values.知识库 || '尚未指定' }}</p>
      <div class="bench-actions">
        <button type="button" class="text-button" @click="section = '提示词'">核对提示词</button>
        <button type="button" class="text-button" @click="section = '知识与工具'">核对知识与工具</button>
        <RouterLink to="/workspace/agents/sandbox">试问记录</RouterLink>
      </div>
      <div class="trial-input">
        <textarea rows="2" placeholder="输入一条模拟问题…" aria-label="试问问题" maxlength="2000" :value="values.试问问题"
          @input="sample = ''; update('试问问题',$event)"></textarea>
        <button type="button" class="primary" :disabled="!values.试问问题?.trim()" @click="sample = values.试问问题.trim()">预览试问　↑</button>
      </div>
      <slot />
    </aside>
  </template>
  <template v-else>
    <section class="v3-primary evaluation">
      <h2>对照版本与候选版本评测</h2>
      <p>使用同一份脱敏评测集，手动填写每项符合要求的样例数。</p>
      <div class="version-fields">
        <label v-for="field in ['对照版本','候选版本','测试范围','样例总数']" :key="field">{{ field }}
          <input :value="values[field]" :type="field === '样例总数' ? 'number' : 'text'" min="1" max="9999999" maxlength="240"
            :placeholder="'请填写' + field" @input="update(field,$event)">
        </label>
      </div>
      <div class="metric" v-for="(item,index) in metrics" :key="item">
        <button type="button" :aria-pressed="index === selected" @click="selected = index">{{ item }}</button>
        <div>
          <label v-for="version in versions" :key="version" class="metric-line" :class="{ down: (change(item) ?? 0) < 0 }">
            <span>{{ version }}</span>
            <span class="track" aria-hidden="true"><i v-if="ratio(version + item) !== undefined" :style="{width: Number(ratio(version + item)) * 100 + '%'}"></i></span>
            <input type="number" min="0" :max="total || 9999999" step="1" placeholder="条数" :aria-label="version + item"
              :value="values[version + item]" @focus="selected = index" @input="update(version + item,$event)">
            <span>/ {{ total || '—' }}</span>
          </label>
        </div>
      </div>
      <div v-if="invalid" class="bench-danger" role="alert">{{ invalid }}</div>
      <div v-else class="bench-notice" role="status">
        <strong>{{ decline.length ? decline.join('、') + '的符合条数下降' : '手动对照结果' }}</strong>
        <p>点击各项指标可记录失败样例。手工计数不会启动评测或变更发布状态。</p>
      </div>
    </section>
    <aside class="v3-inspector failures">
      <h2>失败样例　{{ failed === undefined ? '待核对' : failed + ' / ' + total }}</h2>
      <p>{{ metric }}　·　{{ change(metric) === undefined ? '尚未完成对照' : '候选相对对照变化 ' + change(metric) + ' 条' }}</p>
      <label v-for="field in details" :key="field">{{ field }}
        <textarea rows="2" maxlength="2000" :aria-label="field" :value="values[metric + field]"
          :placeholder="'请填写' + field" @input="update(metric + field,$event)"></textarea>
      </label>
      <label>预期结果<input maxlength="240" :value="values.预期结果" placeholder="请填写预期结果" @input="update('预期结果',$event)"></label>
      <div class="bench-actions">
        <button type="button" @click="selected = (selected + 1) % metrics.length">下一指标</button>
        <button v-if="settings?.试问问题 && !values[metric + '样例问题']" type="button"
          @click="emit('update',{ [metric + '样例问题']:settings.试问问题 })">带入试问草稿</button>
        <RouterLink to="/workspace/agents/configure">返回草稿修正</RouterLink>
      </div>
      <slot />
    </aside>
  </template>
</template>

<style scoped>
.studio,.trial,.evaluation,.failures{font-size:clamp(15px,.665vw,17px)}
.studio.v3-primary,.failures.v3-inspector{background:var(--bg)}
.studio.v3-primary{padding:clamp(24px,2.55vw,66px) clamp(18px,2.66vw,68px)}
.studio-tabs,.trial header,.version-fields{display:flex;gap:clamp(12px,.98vw,25px);flex-wrap:wrap;align-items:center}
.studio-tabs{margin-bottom:clamp(32px,2.5vw,64px)}
.studio-tabs button{padding:0 0 16px;background:transparent;border:0;border-radius:0;font-size:clamp(16px,.74vw,19px)}
.studio-tabs button[aria-pressed=true]{box-shadow:inset 0 -3px var(--text);font-weight:700}
.studio-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:clamp(20px,1.95vw,50px) clamp(16px,.98vw,25px)}
.wide{grid-column:1/-1}
.studio-fields label,.version-fields label,.failures label{font-size:clamp(14px,.625vw,16px);color:var(--muted)}
.studio-fields :is(input,textarea),.version-fields input,.failures :is(input,textarea){width:100%;display:block;margin-top:clamp(8px,.625vw,16px);font-size:clamp(15px,.665vw,17px);color:var(--text);min-height:clamp(46px,2.26vw,58px);padding:14px 17px}
.studio-fields textarea{min-height:clamp(136px,8.91vw,228px)}
.trial.v3-inspector{background:var(--surface);padding:clamp(24px,2.22vw,57px) clamp(18px,3.44vw,88px);border:none}
.trial header{justify-content:space-between}
.trial.v3-inspector h2,.failures.v3-inspector h2{font-size:clamp(21px,.97vw,25px);margin:0;padding:0;border:0}
.trial header+p,.failures>p,.evaluation>p{color:var(--muted);margin-top:22px}
.trial-question,.trial-scope{background:var(--accent-bg);border-radius:15px;padding:clamp(18px,1.05vw,27px);white-space:pre-wrap}
.trial-question{width:73%;margin:clamp(30px,3.5vw,90px) 0 clamp(30px,3.12vw,80px) auto}
.trial h3{display:flex;gap:16px;align-items:center;font-size:clamp(17px,.74vw,19px);margin-bottom:clamp(26px,2.27vw,58px)}
.trial-requirement{font-size:clamp(16px,.82vw,21px);white-space:pre-wrap}
.trial-scope{width:fit-content;color:var(--brand);padding-block:12px;margin:clamp(28px,2.8vw,72px) 0}
.trial-input{border:1px solid var(--border);padding:clamp(15px,1.17vw,30px);border-radius:16px;display:grid;gap:15px;margin:clamp(28px,3.3vw,84px) 0 22px}
.trial-input textarea{border:0;padding:0;min-height:58px}
.trial-input button{justify-self:end;min-width:min(100%,178px)}
.evaluation.v3-primary{padding:clamp(24px,3.67vw,94px) clamp(18px,3.44vw,88px) 28px clamp(18px,4.26vw,109px)}
.version-fields{margin:30px 0 14px}
.version-fields label{flex:1 1 112px;min-width:0}
.metric,.metric-line{display:grid;align-items:center;gap:14px}
.metric{min-height:clamp(142px,7.58vw,194px);grid-template-columns:minmax(130px,18%) minmax(0,1fr);border-bottom:1px solid var(--border)}
.metric>button{font-size:clamp(16px,.78vw,20px);background:none;border:0;padding:0;justify-content:start;font-weight:600}
.metric>button[aria-pressed=true]{color:var(--brand)}
.metric-line{grid-template-columns:auto minmax(0,1fr) 98px auto;color:var(--muted)}
.metric-line+.metric-line{margin-top:10px}
.metric-line input{min-width:0;padding:5px;min-height:40px}
.track,.track i{display:block;height:clamp(10px,.59vw,15px);background:light-dark(#eceff2,var(--soft));border-radius:12px}
.track i{background:#a7afbe}
.metric-line:last-child i{background:#305bc7}
.metric-line.down:last-child i{background:#a25616}
.evaluation .bench-notice{margin-top:clamp(32px,3vw,77px);background:light-dark(#fff5e8,var(--warning-bg))}
@media(min-width:1800px){
  .evaluation .version-fields{margin:18px 0 0}
  .evaluation .version-fields label{display:flex;align-items:center;gap:8px}
  .evaluation .version-fields input{flex:1;min-width:0;background:none;border:0;border-radius:0;border-bottom:1px solid var(--border);font-size:16px;min-height:32px;padding:4px;margin:0}
  .evaluation .metric-line{grid-template-columns:72px minmax(0,1fr) 76px 65px}
  .evaluation .metric-line input{padding:0;text-align:center;border:0;border-bottom:1px solid var(--border);border-radius:0}
  .evaluation .bench-notice{min-height:118px;margin-top:82px}
  .failures.v3-inspector{padding:62px 48px}
  .failures>p{margin-bottom:40px}
  .failures label{display:block;margin:30px 0}
  .failures label :is(input,textarea){height:84px;min-height:44px;font-size:19px;margin:12px 0 0;padding:8px 0;background:none;border:0;border-bottom:1px solid var(--border);border-radius:0}
  .failures label input{height:54px}
  .failures :is(input,textarea):focus{background:var(--surface)}
}
.evaluation .bench-notice p{margin-top:10px}
.failures label,.failures .bench-actions{margin:clamp(18px,1.18vw,30px) 0}
@media(max-width:767px){
  .studio-fields,.metric{grid-template-columns:minmax(0,1fr)}
  .metric{padding-block:16px}.metric-line{gap:6px;grid-template-columns:auto minmax(0,1fr) 68px auto}
  .trial-question{width:100%}
}
</style>
