<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProductPage } from '@/config/workbench'
import type { Values } from '@/stores/modules/drafts'

const props = defineProps<{ page: ProductPage; values: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()
const scope = [
  ['用途', '使用目的', '填写申请用途'],
  ['目标服务', '目标服务', '填写拟接收服务及服务区域'],
  ['范围', '使用范围', '填写适用任务与使用限制'],
  ['期限', '有效期限', '填写截止时间和使用次数'],
]
const categories = ['待分类', '聚合数值', '项目身份信息', '文本片段', '其他']
const onlyFlagged = ref(false)
const parse = (text = '') => [...new Set(text.split(/[\n、，,；;]/).map(s => s.trim()).filter(Boolean))]
const requested = computed(() => parse(props.values.拟外发字段))
const proposed = computed(() => new Set(parse(props.values.准许字段)))
const classes = computed(() => {
  try {
    const pairs = JSON.parse(props.values.字段分类 || '[]') as [string, string][]
    return new Map(pairs.filter(([field, category]) => requested.value.includes(field) && categories.includes(category)))
  } catch {
    return new Map<string, string>()
  }
})
// 这里只核对申请草稿中的字段名，不能据此断言字段获得了外发权限。
const fields = computed(() => requested.value.map(name => {
  const category = classes.value.get(name) || '待分类'
  const reason = !proposed.value.has(name) ? '未列入准许字段' :
    category === '项目身份信息' ? '需核实身份信息' : category === '待分类' ? '待分类' : ''
  return { name, category, reason }
}))
const flagged = computed(() => fields.value.filter(f => f.reason))
const extra = computed(() => [...proposed.value].filter(item => !requested.value.includes(item)))
const visible = computed(() => onlyFlagged.value ? flagged.value : fields.value)
function update(field: string, event: Event) {
  const text = (event.target as HTMLInputElement).value
  const patch: Values = { [field]: text }
  if (field === '拟外发字段') {
    const names = new Set(parse(text))
    patch.字段分类 = JSON.stringify([...classes.value].filter(([name]) => names.has(name)))
  }
  emit('update', patch)
}
function categorize(name: string, event: Event) {
  const next = new Map(classes.value)
  next.set(name, (event.target as HTMLSelectElement).value)
  emit('update', { 字段分类: JSON.stringify([...next]) })
}
function remove(name: string) {
  const next = new Map(classes.value)
  next.delete(name)
  emit('update', { 拟外发字段: requested.value.filter(item => item !== name).join('、'), 字段分类: JSON.stringify([...next]) })
}
</script>

<template>
  <section class="v3-primary operation export-request" :aria-label="page.title">
    <h2>申请内容</h2>
    <p>本次登录草稿　 ·　 发起人和项目权限待核实</p>
    <dl>
      <template v-for="[field, caption, hint] in scope" :key="field">
        <dt><label :for="'request-' + field">{{ caption }}</label></dt>
        <dd>
          <input :id="'request-' + field" :aria-label="field" :value="values[field]" maxlength="240"
            :placeholder="hint" @input="update(field, $event)">
        </dd>
      </template>
      <dt>检测结果</dt>
      <dd role="status">
        {{ requested.length ? '拟外发 ' + requested.length + ' 项，需核对 ' + flagged.length + ' 项。尚未取得授权记录。' : '等待录入拟外发字段' }}
      </dd>
    </dl>
    <header>
      <h3>字段清单</h3>
      <button v-if="requested.length" type="button" class="text-button" :aria-pressed="onlyFlagged" @click="onlyFlagged = !onlyFlagged">
        {{ onlyFlagged ? '查看全部' : '仅看需核对项' }}
      </button>
    </header>
    <textarea aria-label="拟外发字段" :value="values.拟外发字段" rows="2" maxlength="1500"
      placeholder="填写拟外发的字段名，用顿号或换行分隔。不要填写字段值。" @input="update('拟外发字段', $event)"></textarea>
    <div v-for="item in visible" :key="item.name" class="field-row">
      <strong>{{ item.name }}</strong>
      <select :aria-label="item.name + '的分类'" :value="item.category" @change="categorize(item.name, $event)">
        <option v-for="kind in categories" :key="kind">{{ kind }}</option>
      </select>
      <span :class="item.reason ? 'flag' : 'info'">{{ item.reason || '待核验授权' }}</span>
      <button type="button" class="text-button" :aria-label="'移除' + item.name" @click="remove(item.name)">移除</button>
    </div>
    <p v-if="requested.length && !visible.length">当前筛选下没有字段，仍需核实正式授权。</p>
    <p v-if="extra.length" class="extra">准许字段中另有未申请的项目，请核实是否应保留。<br>{{ extra.join('、') }}</p>
  </section>
  <aside class="v3-inspector detail-rail export-rail">
    <h2>数据负责人审核</h2>
    <div class="notice">
      <strong>{{ flagged.length ? '存在需要核对的字段' : '尚未核实外发权限' }}</strong>
      <p>逐项核对字段、用途和期限。仅填写准许字段不会产生授权，未经授权的内容不得外发。</p>
    </div>
    <label>准许字段
      <input :value="values.准许字段" maxlength="1500" placeholder="仅填写字段名，使用顿号分隔" @input="update('准许字段', $event)">
    </label>
    <label>复核说明
      <textarea :value="values.复核说明" rows="5" maxlength="2000" placeholder="记录需移除的字段、脱敏要求或退回原因" @input="update('复核说明', $event)"></textarea>
    </label>
    <p class="footnote">仅核对字段名称和处理方式，请勿录入客户原文或密钥。</p>
    <slot />
  </aside>
</template>

<style scoped>
.export-request,.export-rail {
  --rule:light-dark(#e6e6e6,var(--border));
  --minor:clamp(14px,.665vw,17px);
  color:var(--text);font-size:clamp(16px,.703vw,18px)
}
.workbench .export-request {padding:clamp(26px,3.59vw,92px) clamp(18px,4.06vw,104px) clamp(24px,2vw,52px) clamp(18px,4.38vw,112px)}
.workbench .export-request h2,.workbench .export-rail h2 {font-size:clamp(21px,1vw,26px);color:var(--text);border:none;padding:0;margin:0}
.export-request p,.export-rail p {margin:0;font-size:var(--minor);line-height:1.55}
.export-request p {color:var(--muted);margin-top:clamp(16px,1.21vw,31px)}
.export-request dl {display:grid;grid-template-columns:minmax(0,273fr) minmax(0,1011fr);margin:clamp(30px,2.43vw,62px) 0 clamp(34px,2.5vw,64px)}
.export-request :is(dt,dd) {display:flex;align-items:center;min-height:clamp(72px,3.79vw,97px);margin:0;border-top:1px solid var(--rule);padding:12px 0}
.export-request dt {color:var(--muted);font-size:var(--minor)}
.export-request :is(input,textarea),.export-rail :is(input,textarea) {display:block;width:100%;min-width:0}
.export-request input,.field-row select {padding:4px 8px;border-color:transparent}
.export-request input:hover,.field-row select:hover {border-color:var(--border)}
.export-request header {display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:clamp(16px,1.45vw,37px)}
.export-request h3 {margin:0}
.field-row {display:grid;align-items:center;grid-template-columns:minmax(0,32fr) minmax(0,38fr) minmax(0,23fr) auto;gap:12px;border-top:1px solid var(--rule);min-height:clamp(74px,3.44vw,88px)}
.field-row select {max-width:100%;justify-self:start;color:var(--muted)}
.field-row span {font-size:var(--minor);padding:8px;text-align:center;border-radius:8px}
.field-row .flag {background:var(--error-bg);color:var(--error)}
.export-request .extra {color:var(--warning)}
.workbench .export-rail {padding-top:clamp(28px,2.77vw,71px);background:var(--bg)}
.export-rail .notice {min-height:clamp(100px,4.61vw,118px);padding:17px 22px;background:light-dark(#fff5e8,var(--warning-bg));color:var(--warning);border-radius:12px;margin:clamp(32px,3.55vw,91px) 0 clamp(32px,3.94vw,101px);font-size:var(--minor)}
.export-rail .notice p {margin-top:10px}
.export-rail label {color:var(--muted);font-size:var(--minor);margin-bottom:clamp(26px,2.97vw,76px)}
.export-rail label :is(input,textarea) {margin-top:16px;min-height:clamp(46px,2.27vw,58px)}
.export-rail label textarea {min-height:clamp(135px,7.62vw,195px);max-height:none;padding:20px}
.export-rail .footnote {color:var(--muted);margin-top:auto}
@media(max-width:800px) {
  .field-row {grid-template-columns:repeat(2,minmax(0,1fr));padding-block:14px}
  .export-request dl {grid-template-columns:minmax(0,1fr)}
  .export-request dt {min-height:0;padding-bottom:0}
  .export-request dd {border-top:none}
}
</style>
