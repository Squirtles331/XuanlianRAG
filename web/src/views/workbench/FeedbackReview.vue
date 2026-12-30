<script setup lang="ts">
import { computed, ref } from 'vue'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import type { ProductPage } from '@/config/workbench'

const props = defineProps<{page: ProductPage; values: Values}>()
const emit = defineEmits<{update:[patch:Values]}>()
const drafts = useDrafts()
const redacting = props.page.slug === 'redaction'
const feedback = computed(() => drafts.entries['/workspace/questions/feedback']?.values)
const source = computed(() => drafts.entries['/workspace/feedback/review']?.values)
const labels = redacting ? ['问题','依据','预期结果'] : ['原回答','引用片段','建议修正']
const token = ref('')
const editing = ref(false)
const previous = ref<Values>()
const fields = computed(() => labels.map((label,index) => {
  const original = redacting ? source.value?.[['测试问题','引用片段','预期结果'][index]] : feedback.value?.[label]
  return { label, text: props.values[label] ?? original ?? '' }
}))
const matches = computed(() => token.value.trim() ? fields.value.reduce((n,f) => n+f.text.split(token.value.trim()).length-1,0) : 0)
function revise(label:string,event:Event) {
  emit('update',{[label]:(event.target as HTMLTextAreaElement).value})
}
function redact() {
  if (!matches.value) return
  previous.value = Object.fromEntries(fields.value.map(f=>[f.label,f.text]))
  emit('update',Object.fromEntries(fields.value.map(f => [f.label,f.text.replaceAll(token.value.trim(),'【已隐去】')])))
  token.value = ''
}
</script>
<template>
  <div class="operation feedback-review" :class="{redacting}">
    <header>
      <div>
        <h2>{{ redacting ? '回归样例脱敏预览' : '这条引用能支持回答吗？' }}</h2>
        <p v-if="redacting">请逐项核实企业、人员、设备编号和原始文件标识。</p>
        <p v-else>来自回答反馈　/　{{ feedback?.问题类型 || '待核对类型' }}　/　{{ feedback?.满意度 || '尚未评分' }}</p>
      </div>
      <button type="button" @click="editing = !editing">{{ editing ? '预览' : '编辑内容' }}</button>
    </header>
    <div v-if="redacting" class="bench-actions">
      <input v-model="token" aria-label="待隐去的文字" placeholder="输入要隐去的文字" maxlength="120" @keydown.enter.prevent="redact">
      <button type="button" :disabled="!matches" @click="redact">隐去 {{ matches }} 处</button>
      <button type="button" :disabled="!previous" @click="previous && emit('update',previous); previous = undefined">撤销替换</button>
    </div>
    <div v-for="(field,index) in fields" :key="field.label" class="passage">
      <strong>{{ redacting ? '0'+ (index+1)+'　' : '' }}{{ field.label }}</strong>
      <textarea v-if="editing" :aria-label="field.label" :value="field.text" maxlength="2000" rows="3"
        @input="revise(field.label,$event)"></textarea>
      <p v-else>{{ field.text || '暂无' + field.label + '，可编辑本次核对内容。' }}</p>
    </div>
    <RouterLink :to="redacting ? '/workspace/feedback/review' : '/workspace/questions/feedback'">
      {{ redacting ? '核对修正建议' : '核对原反馈　·　' + (feedback?.关联位置 || '未关联原文') }}　›
    </RouterLink>
  </div>
</template>
<style scoped>
.feedback-review{padding:clamp(10px,1.8vw,46px) clamp(0px,1.65vw,42px)}
header{display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;align-items:start;margin-bottom:clamp(32px,3.1vw,79px)}
header p{color:var(--muted);margin:0}
.passage{padding:clamp(20px,1.25vw,32px);border-radius:16px;margin-bottom:clamp(16px,1.1vw,28px);min-height:clamp(135px,7.8vw,200px);background:var(--bg)}
.passage:nth-of-type(1){color:var(--error);background:light-dark(#fff1f1,var(--error-bg))}
.passage:nth-of-type(3){color:var(--success);background:light-dark(#ecf8f3,var(--success-bg))}
.passage strong{font-size:.9em}
.passage p{margin-top:clamp(16px,1.35vw,34px);white-space:pre-wrap}
textarea{width:100%;margin-top:12px}
.feedback-review>a{display:block;background:var(--bg);color:var(--text);border-radius:12px;padding:16px 22px;margin-top:clamp(30px,3.4vw,87px)}
.redacting{min-height:clamp(0px,43.44vw,1112px);background:var(--surface);padding:clamp(18px,2vw,51px);border:1px solid var(--border);border-radius:16px}
.redacting .passage{margin:0;padding-inline:0;border-bottom:1px solid var(--border);background:var(--surface);color:var(--ink)}
.redacting .bench-actions{margin-bottom:24px}
.redacting input{flex:1;min-width:min(200px,100%)}
@media(min-width:1800px){
  .feedback-review:not(.redacting){padding:46px 40px 0 46px}
  .feedback-review:not(.redacting) header{min-height:170px;margin:0}
  .feedback-review:not(.redacting) h2{font-size:27px}
  .passage{min-height:197px;margin-bottom:31px}
}
@media(max-width:660px){.feedback-review{padding:0}.redacting{padding:16px}}
</style>
