<script setup lang="ts">
import { computed } from 'vue'
import type { Values } from '@/stores/modules/drafts'

const props = defineProps<{values:Values}>()
const emit = defineEmits<{update:[patch:Values]}>()
const metrics = ['基线回答有据','候选回答有据','基线引用正确','候选引用正确']
const total = computed(() => Number(props.values.样例总数))
const rows = computed(() => metrics.map(label => {
  const raw = props.values[label]
  const valid = total.value > 0 && Number.isSafeInteger(total.value) &&
    /^\d{1,8}$/.test(raw || '') && Number(raw) <= total.value
  const percentage = valid ? Number(raw) / total.value * 100 : undefined
  return {label, percentage, invalid:!!raw && !valid}
}))
const summary = computed(() => {
  const [a,b,c,d] = rows.value.map(r => r.percentage)
  if (a===undefined || b===undefined || c===undefined || d===undefined) return '填写同一批样例的总数和四项通过数后可查看变化。'
  const delta = (change:number) => change === 0 ? '持平' : (change>0?'增加 ':'减少 ') + Number(Math.abs(change).toFixed(2)) + ' 个百分点'
  return '回答有据比例' + delta(b-a) + '，引用正确比例' + delta(d-c) + '。'
})
function revise(label:string,e:Event) {
  emit('update',{[label]:(e.target as HTMLInputElement).value})
}
</script>
<template>
  <section class="experiment">
    <h2>检索策略对照实验</h2>
    <div class="bench-between">
      <span>比较同一批脱敏样例的通过比例，仅供本次核查。</span>
      <label>样例总数 <input type="number" min="1" max="99999999" :value="values.样例总数" @input="revise('样例总数',$event)"></label>
    </div>
    <div class="metric" v-for="row in rows" :key="row.label">
      <label>{{ row.label }}
        <span><input :aria-label="row.label+'通过数'" type="number" min="0" :max="total>0?total:99999999"
          :value="values[row.label]" @input="revise(row.label,$event)"> 条通过</span>
      </label>
      <div class="track" aria-hidden="true"><span v-if="row.percentage!==undefined" :style="{width:row.percentage+'%'}"></span></div>
      <strong>{{ row.percentage===undefined ? '待填写' : Number(row.percentage.toFixed(2))+'%' }}</strong>
    </div>
    <p class="bench-danger" role="alert" v-if="rows.some(row=>row.invalid)">请填写正整数样例总数，通过数不能超过样例总数。</p>
    <p class="summary" role="status" v-else>{{ summary }}</p>
  </section>
</template>
<style scoped>
.experiment .bench-between{color:var(--muted);padding-bottom:clamp(22px,1.8vw,46px);margin-bottom:0;border-bottom:1px solid var(--border)}
.metric{display:grid;grid-template-columns:37fr 49fr 10fr;align-items:center;gap:2%;border-bottom:1px solid var(--border);min-height:clamp(122px,6.84vw,175px);font-size:clamp(16px,.86vw,22px)}
.metric label span{display:block;margin-top:12px;color:var(--muted);font-size:.85em}
.experiment input{width:clamp(95px,5vw,128px);min-height:38px;font-size:17px;padding:4px 8px}
.track{background:light-dark(#e9edf4,var(--border));height:18px;border-radius:24px;overflow:hidden}
.track span{display:block;height:100%;background:#4080e8;border-radius:inherit}
.metric:nth-child(odd) .track span{background:#829bcc}
.summary{margin-top:clamp(20px,2vw,52px);padding:20px 0;color:var(--label)}
@media(max-width:650px){.metric{grid-template-columns:1fr auto}.track{grid-row:2;grid-column:1/-1;margin-bottom:14px}}
</style>
