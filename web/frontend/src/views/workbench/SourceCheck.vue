<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ProductPage } from '@/config/workbench'
import type { Values } from '@/stores/modules/drafts'

const props = defineProps<{ page: ProductPage; values: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()
const facts = computed(() => props.page.slug === 'facts')
const feedback = computed(() => props.page.slug === 'feedback')
const sources = ['来源一', '来源二']
const feedbackFields = ['原回答', '引用片段', '建议修正']
const details = ['班次', '登记时长', '已剔除检修']
const fields = computed(() => feedback.value ? feedbackFields : sources)
const prompts: Values = {
  来源一: '记录资料名称、版本、位置和原文…',
  来源二: '记录另一份资料的出处和原文…',
  原回答: '粘贴需要复核的回答…',
  引用片段: '保留与原回答对应的引用依据…',
  建议修正: '说明建议如何更正，并注明依据…',
}
const comparing = ref(false)
watch(() => props.page.path, () => { comparing.value = false })
function revise(field: string, event: Event) {
  emit('update', { [field]: (event.target as HTMLInputElement).value })
}
const annotation = computed(() => feedback.value ? '补充说明' : '问题')
const ready = computed(() => fields.value.slice(0, 2).every(k => props.values[k]?.trim()))
// 仅标注两端相同文字之间的差异。不同字面表述不等同于事实冲突。
const diff = computed(() => {
  const [left, right] = fields.value.slice(0, 2).map(k => Array.from(props.values[k] || ''))
  const len = Math.min(left.length, right.length)
  let prefix = 0
  let suffix = 0
  while (prefix < len && left[prefix] === right[prefix]) prefix++
  while (suffix < len - prefix && left[left.length - 1 - suffix] === right[right.length - 1 - suffix]) suffix++
  return [left, right].map(text => ({
    leading: text.slice(0, prefix).join(''),
    middle: text.slice(prefix, text.length - suffix).join(''),
    trailing: text.slice(text.length - suffix).join(''),
  }))
})
const conflictHint = computed(() => {
  if (!ready.value) return '录入两份资料后，可对照原文和统计范围。'
  if (!diff.value.some(d => d.middle)) return '两份文字相同。仍需核对来源版本与适用范围。'
  return '两份文字有差异。请核对时间范围、单位和扣除条件。'
})
function citation(source: string) {
  const v = props.values
  return [source + ' · ' + v[source]?.trim(), v[source + '位置'], v[source + '数值'], v[source + '口径'],
    ...details.map(key => v[source + key] && key + ' ' + v[source + key]), v[source + '原文']]
    .filter(t => t?.trim()).join('　')
}
const selected = computed(() => sources.find(s => props.values[s]?.trim() && props.values['采用依据'] === citation(s)))
function adopt(source: string) {
  if (!props.values[source]?.trim() || selected.value === source) return
  const text = citation(source)
  if (text.length > 2000) return
  if (props.values['采用依据']?.trim() && !window.confirm('将当前采用依据替换为所选记录？两份来源都会保留。')) return
  emit('update', { 采用依据: text })
}
const showing = ref('')
</script>

<template>
  <div v-if="facts" class="source-facts">
    <h2>{{ values['事实名称'] || '需要核对哪项事实？' }}</h2>
    <p>{{ values['差异说明'] || '分别记录来源、统计口径和数值，核对是否可以直接比较。' }}</p>
    <div class="evidence">
      <article v-for="(source, i) in sources" :key="source">
        <header>
          <span>0{{ i + 1 }}</span>
          <div>
            <input class="name" :aria-label="source" :value="values[source]" :placeholder="source + ' · 文档与版本'"
              maxlength="500" @input="revise(source, $event)">
            <input :aria-label="source + '位置'" :value="values[source + '位置']" placeholder="页码 / 表格 / 行号"
              maxlength="160" @input="revise(source + '位置', $event)">
          </div>
        </header>
        <input class="amount" :aria-label="source + '数值及单位'" :value="values[source + '数值']" placeholder="数值及单位"
          maxlength="120" @input="revise(source + '数值', $event)">
        <input class="definition" :aria-label="source + '统计口径'" :value="values[source + '口径']" placeholder="填写统计口径"
          maxlength="240" @input="revise(source + '口径', $event)">
        <label v-for="key in details" :key="key">{{ key }}
          <input :aria-label="source + key" :value="values[source + key]" placeholder="未填写"
            maxlength="120" @input="revise(source + key, $event)">
        </label>
        <textarea v-if="showing === source" :aria-label="source + '原文'" :value="values[source + '原文']" rows="3"
          placeholder="录入要核对的原文片段…" maxlength="1000" @input="revise(source + '原文', $event)"></textarea>
        <p v-if="citation(source).length > 2000" role="alert">引用超过 2000 字，请缩短后再选用。</p>
        <footer>
          <button type="button" :aria-expanded="showing === source" @click="showing = showing === source ? '' : source">
            {{ showing === source ? '收起原文' : values[source + '原文'] ? '查看原文' : '补充原文' }}
          </button>
          <button type="button" :aria-pressed="selected === source" :disabled="!values[source]?.trim() || citation(source).length > 2000" @click="adopt(source)">
            {{ selected === source ? '已选为依据' : '采用此来源' }}
          </button>
        </footer>
      </article>
    </div>
    <p role="status">{{ values['采用依据'] && !selected ? '采用依据与当前来源不同，请核对引用内容。' : '保留两份来源。选用仅填写本次草稿的采用依据，不会确认企业事实。' }}</p>
  </div>

  <div v-else class="source-chat">
    <p class="question">{{ feedback ? '这条回答是否解决了你的问题？' : values['问题'] || '需要核对哪两份资料的统计口径？' }}</p>
    <div class="assistant">
      <h2><img src="@/assets/v3/logo.svg" width="34" height="34" alt="">问答核对</h2>
      <p>{{ feedback ? (values['关联位置'] || '对照原回答与引用，记录需要修正的内容。') : (values['时间范围'] || conflictHint) }}</p>
    </div>
    <section v-for="(field, i) in fields" :key="field">
      <label :for="'source-field-' + i">{{ field }}</label>
      <p v-if="comparing && i < 2" class="comparison">{{ diff[i].leading }}<mark>{{ diff[i].middle }}</mark>{{ diff[i].trailing }}</p>
      <textarea v-else :id="'source-field-' + i" :value="values[field]" :aria-label="field" :placeholder="prompts[field]" rows="2"
        maxlength="2000" @input="revise(field, $event)"></textarea>
    </section>
    <section v-if="!feedback">
      <h3>差异核对</h3>
      <p>{{ values['差异说明'] || conflictHint }}</p>
    </section>
    <div class="composer">
      <textarea :aria-label="feedback ? '追加反馈说明' : '编辑核对问题'" :value="values[annotation]" :maxlength="feedback ? 2000 : 240"
        rows="2" :placeholder="feedback ? '补充需要复核的细节…' : '填写需要澄清的问题…'" @input="revise(annotation, $event)"></textarea>
      <footer>
        <span>{{ comparing ? '着色处仅表示文字差异' : '仅核对本页录入的内容' }}</span>
        <button type="button" class="primary" :disabled="!ready && !comparing" :aria-pressed="comparing" @click="comparing = !comparing">
          {{ comparing ? '返回编辑' : feedback ? '对照引用' : '比较原文' }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
:global(.workbench .v3-primary:has(> .source-facts)),
:global(.workbench .v3-primary:has(> .source-chat)) {padding:0}
.source-facts,.source-chat {
  --small:clamp(14px,.67vw,17px);
  --medium:clamp(16px,.82vw,21px);
  --rule:light-dark(#e6e6e6,var(--border));
  font-size:var(--medium);min-width:0
}
:where(.source-facts,.source-chat) :is(input,textarea) {
  display:block;width:100%;min-width:0;border-color:transparent;line-height:1.5;
  padding:2px 4px;min-height:34px
}
:where(.source-facts,.source-chat) :is(input,textarea):hover {border-color:var(--border)}
textarea {resize:vertical;max-height:none}
footer {display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;font-size:var(--small)}
footer button {min-height:clamp(44px,2.19vw,56px)}
.source-facts {padding:clamp(28px,3.59vw,92px) clamp(18px,2.38vw,61px) 32px clamp(18px,4.22vw,108px)}
.workbench .v3-primary .source-facts h2 {font-size:clamp(22px,1.17vw,30px);margin-bottom:clamp(20px,1.56vw,40px);color:var(--text)}
.source-facts p {font-size:clamp(15px,.7vw,18px);color:var(--muted);margin:0;white-space:pre-wrap}
.evidence {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:clamp(16px,1.44vw,37px);margin:clamp(36px,3.05vw,78px) 0 clamp(24px,2.34vw,60px)}
.evidence article {display:flex;flex-direction:column;min-width:0;padding:clamp(20px,1.45vw,37px) clamp(18px,1.6vw,41px) clamp(22px,2.14vw,55px);border:1px solid var(--rule);border-radius:16px;min-height:clamp(515px,28.04vw,718px)}
.evidence header {display:flex;gap:clamp(8px,.8vw,20px);align-items:start;min-height:clamp(90px,5.46vw,140px)}
.evidence header span {padding:8px 11px;border-radius:10px;color:var(--brand);background:var(--accent-bg);font-size:var(--small)}
.evidence header div {flex:1;min-width:0}
.evidence header input:not(.name) {font-size:var(--small);margin-top:10px;color:var(--muted)}
.evidence .name {font-weight:600}
.evidence .amount {font-size:clamp(24px,1.48vw,38px);font-weight:600}
.evidence .definition {color:var(--brand);font-size:clamp(15px,.7vw,18px);margin:clamp(8px,.7vw,18px) 0 clamp(23px,1.64vw,42px)}
.evidence label {display:flex;align-items:center;gap:12px;font-size:var(--small);border-top:1px solid var(--rule);min-height:clamp(60px,3.09vw,79px);color:var(--muted)}
.evidence label input {flex:1;text-align:end}
.evidence textarea {border-color:var(--border);margin-top:12px}
.evidence footer {display:grid;grid-template-columns:minmax(0,220fr) minmax(0,374fr);gap:clamp(10px,1.2vw,31px);margin-top:auto;padding-top:clamp(18px,1.34vw,34px)}
.evidence [aria-pressed=true] {color:var(--brand);background:var(--accent-bg);border-color:transparent}
.source-chat {display:flex;flex-direction:column;min-height:calc(100dvh - var(--bar-height) - var(--head-height));padding:clamp(20px,2.93vw,75px) clamp(18px,2.97vw,76px) clamp(18px,2.73vw,70px) clamp(18px,2.42vw,62px)}
.source-chat p {margin:0;white-space:pre-wrap;color:var(--label)}
.source-chat .question {width:82.15%;align-self:end;border-radius:18px;background:light-dark(#f6f8fb,var(--bg));min-height:clamp(90px,5.31vw,136px);padding:clamp(18px,1.2vw,31px);font-size:clamp(18px,.94vw,24px);color:var(--text);margin-bottom:clamp(40px,2.77vw,71px)}
.source-chat .assistant {min-height:clamp(120px,6.25vw,160px)}
.workbench .v3-primary .source-chat h2,.source-chat h3,.source-chat label {font-weight:600;font-size:clamp(18px,.9vw,23px);line-height:1.5;margin:0 0 12px;color:var(--ink)}
.workbench .v3-primary .source-chat h2 {display:flex;align-items:center;gap:18px;margin-bottom:26px;color:var(--text)}
.source-chat section,.source-chat .assistant p {margin-inline:clamp(0px,2.07vw,53px) clamp(0px,1vw,26px)}
.source-chat .assistant p {color:var(--muted);font-size:clamp(15px,.78vw,20px)}
.source-chat section {min-height:clamp(126px,5.74vw,147px)}
.source-chat section textarea {color:var(--label)}
.comparison {margin-bottom:16px}
.comparison mark {color:var(--warning);background:var(--warning-bg)}
.composer {margin:clamp(28px,2.54vw,65px) 4px 0 10px;padding:clamp(16px,1.02vw,26px) clamp(15px,1.25vw,32px);border:1px solid var(--border);border-radius:18px;min-height:clamp(154px,7.62vw,195px)}
.composer footer {margin-top:12px;color:var(--brand)}
.composer button {min-width:clamp(112px,5.74vw,147px)}
@media(max-width:767px) {
  .evidence {grid-template-columns:minmax(0,1fr)}
  .source-chat .question {width:95%}
  .source-chat section,.source-chat .assistant p,.composer {margin-inline:0}
  .source-chat .assistant {margin-bottom:12px}
}
</style>
