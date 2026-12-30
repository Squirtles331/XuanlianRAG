<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Values } from '@/stores/modules/drafts'

const props = defineProps<{ values:Values; fields:string[] }>()
const emit = defineEmits<{ update:[patch:Values] }>()
const active = ref(Number(props.values.当前阶段 || 0))
const stages = computed<Values[]>(() => {
  const stored = JSON.parse(props.values.分期计划 || '[]') as Values[]
  const copy = Object.fromEntries(props.fields.map(k => [k,props.values[k] || '']))
  stored[active.value] = copy
  return stored
})
const dates = computed(() => stages.value.map(item => ({
  start: Date.parse(item.开始日期), end:Date.parse(item.截止日期),
})))
const first = computed(() => Math.min(...dates.value.map(p=>p.start).filter(Number.isFinite)))
const week = 7*86400000
const span = computed(() => {
  const latest = Math.max(...dates.value.map(p=>p.end).filter(Number.isFinite))
  return isFinite(latest-first.value) ? Math.max(1,Math.ceil((latest-first.value+86400000)/(6*week))) : 1
})
function position(i:number) {
  const {start,end} = dates.value[i]
  if (!Number.isFinite(start+end) || end < start) return
  const total = 6*span.value*week
  return {left:(start-first.value)/total*100+'%',width:(end-start+86400000)/total*100+'%'}
}
function choose(index:number, items:Values[]) {
  const current = items[index] || Object.fromEntries(props.fields.map(k => [k,'']))
  items[index] = current
  active.value = index
  emit('update',{...current,当前阶段:String(index),分期计划:JSON.stringify(items)})
}
function remove() {
  if (!window.confirm('移除当前任务并重新计算路线？')) return
  choose(0, stages.value.filter((_,i)=>i!==active.value))
}
</script>
<template>
  <div class="phase-planner">
    <h2>分期建设计划</h2>
    <p class="bench-note">在右侧填写开始日期与截止日期，排期会按最早的起始日自动对齐。时间和预算均为规划假设。</p>
    <div class="plan-actions">
      <button type="button" @click="choose(stages.length,stages.slice())">＋ 添加阶段</button>
      <button v-if="stages.length>1" type="button" @click="remove">移除本阶段</button>
    </div>
    <div class="gantt" role="region" aria-label="排期表" tabindex="0">
      <div class="timeline"><span>建设任务</span><span class="head" v-for="n in 6" :key="n">第 {{ 1+(n-1)*span }} 周</span></div>
      <button v-for="(item,i) in stages" type="button" class="timeline" :key="i"
        :aria-pressed="i === active" @click="choose(i,stages.slice())">
        <span>{{ String(i+1).padStart(2,'0') }}　{{ item.阶段名称 || item.建设任务 || '未命名阶段' }}</span>
        <span class="track">
          <span v-if="position(i)" class="bar" :style="position(i)" :title="item.开始日期+' 至 '+item.截止日期"></span>
          <span v-else>待核对日期</span>
        </span>
      </button>
    </div>
    <p v-if="stages.some(s => s.开始日期 && s.截止日期 && s.开始日期 > s.截止日期)" role="alert" class="bench-danger">有阶段截止日期早于开始日期，请调整排期。</p>
    <div class="rail-note"><strong>第 {{ active+1 }} 阶段　·　前置条件</strong><p>{{ values.前置条件 || '待填写前置条件，核对后续任务对时间窗口和资源的依赖。' }}</p></div>
  </div>
</template>
<style scoped>
.gantt{overflow:auto;margin:32px 0 54px}
@media(min-width:1800px){
  .phase-planner{position:relative;padding:clamp(20px,1.3vw,34px) 1.9vw 0}
  .phase-planner h2{font-size:27px}
  .phase-planner .bench-note{margin-bottom:67px;font-size:17px}
  .phase-planner .plan-actions{position:absolute;top:26px;right:1.9vw}
  .phase-planner .gantt{min-height:650px;margin-bottom:70px}
  .phase-planner .timeline{min-height:114px;border-bottom:1px solid light-dark(#f2f3f5,var(--border));font-size:18px}
  .phase-planner div.timeline{min-height:58px}
  .phase-planner .timeline .head{background:transparent;border:none}
  .phase-planner .rail-note{margin-top:12px;min-height:118px;background:light-dark(#eaf1fd,var(--accent-bg));font-size:17px}
  .phase-planner .rail-note p{margin:8px 0}
  .phase-planner .bar{height:49px}
}
.timeline{display:grid;min-width:715px;width:100%;grid-template-columns:minmax(185px,29%) repeat(6,minmax(0,1fr));padding:0;border-radius:0;gap:0;border:none;border-bottom:1px solid var(--border);min-height:clamp(76px,5vw,128px);align-items:stretch;text-align:left}
.timeline>span{padding:14px;display:flex;align-items:center;overflow-wrap:anywhere}
.timeline .head{justify-content:center;background:var(--bg);border-inline-start:1px solid var(--border)}
.timeline[aria-pressed=true]{color:var(--brand);font-weight:600}
.track{grid-column:2/-1;position:relative;background:repeating-linear-gradient(to right,var(--border),var(--border) 1px,transparent 1px,transparent calc(100%/6))}
.bar{position:absolute;min-width:3px;height:28px;border-radius:8px;background:var(--brand)}
.plan-actions{display:flex;gap:14px;flex-wrap:wrap}
</style>
