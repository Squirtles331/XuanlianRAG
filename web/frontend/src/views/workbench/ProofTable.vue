<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Values } from '@/stores/modules/drafts'
const props = defineProps<{values:Values}>()
const emit = defineEmits<{update:[patch:Values]}>()
const selected = ref(0)
const changes = computed(() => {
  const a = (props.values.原始内容 || '').split('\n')
  const b = (props.values.校对内容 || '').split('\n')
  return Array.from({length:Math.max(a.length,b.length)},(_,i) => {
    const left = a[i] || ''
    const right = b[i] || ''
    return {left,right,result:!right?'待校对':!left?'缺原文':left===right?'相同':'已修改'}
  })
})
function input(label:string,event:Event) {
  emit('update',{[label]:(event.target as HTMLTextAreaElement).value})
  selected.value = Math.min(changes.value.length-1,selected.value)
}
function resetLine() {
  const lines = (props.values.校对内容 || '').split('\n')
  lines[selected.value] = changes.value[selected.value].left
  emit('update',{校对内容:lines.join('\n')})
}
</script>
<template>
  <div class="proof">
    <h2>{{ values.原文位置 || '原页定位与校对' }}</h2>
    <p class="bench-note">按原始行号核对提取结果和单位。点击一行对照原文，校对不会覆盖原件。</p>
    <div class="diff" role="region" aria-label="提取差异" tabindex="0">
      <div class="row head"><span>行号</span><span>原始内容</span><span>校对内容</span><span>状态</span></div>
      <button v-for="(item,i) in changes" class="row" type="button" :key="i" :aria-pressed="i===selected" @click="selected=i">
        <span>{{ i+1 }}</span><span>{{ item.left || '未提供' }}</span><span>{{ item.right || '未填写' }}</span><small>{{ item.result }}</small>
      </button>
    </div>
    <div class="inputs">
      <label v-for="name in ['原始内容','校对内容']" :key="name">{{ name }}
        <textarea rows="4" :value="values[name]" :aria-label="name" maxlength="2000" @input="input(name,$event)"></textarea>
      </label>
    </div>
    <div class="bench-between">
      <span>第 {{ selected+1 }} 行　·　{{ changes[selected].result }}</span>
      <button type="button" :disabled="!changes[selected].left || changes[selected].result==='相同'" @click="resetLine">采用本行原文</button>
    </div>
  </div>
</template>
<style scoped>
.proof h2{font-size:clamp(20px,.98vw,25px)}
.diff{overflow:auto;border-top:1px solid var(--border);padding-top:clamp(18px,1.64vw,42px);min-height:clamp(212px,19.5vw,500px);max-height:560px}
.row{display:grid;grid-template-columns:10fr 36fr 36fr 18fr;text-align:left;padding:16px 24px;min-height:clamp(76px,4.3vw,110px);gap:16px;width:100%;border:0;border-radius:0;border-bottom:1px solid var(--border);min-width:565px;font-size:.94em;align-items:center}
.row span{overflow-wrap:anywhere;white-space:pre-wrap;min-width:0}
.row.head{background:light-dark(#f5f6f8,var(--bg));min-height:clamp(48px,2.58vw,66px);position:sticky;top:0}
.row[aria-pressed=true] small{color:var(--brand);background:var(--accent-bg);padding:9px;text-align:center}
.inputs{background:var(--bg);display:grid;grid-template-columns:1fr 1fr;gap:18px;padding:clamp(16px,1.1vw,28px);border-radius:12px}
.inputs label{min-width:0}.inputs textarea{display:block;width:100%;margin-top:12px}
@media(max-width:680px){.inputs{grid-template-columns:1fr}}
</style>
