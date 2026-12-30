<script setup lang="ts">
import { computed, ref } from 'vue'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import type { ProductPage } from '@/config/workbench'
import DraftFields from './DraftFields.vue'

const props = defineProps<{ page: ProductPage; values: Values }>()
const emit = defineEmits<{ update: [patch:Values] }>()
const drafts = useDrafts()
const active = ref(0)
const goal = computed(() => drafts.entries['/workspace/collaboration/orchestration']?.values)
const delegation = computed(() => drafts.entries['/workspace/collaboration/delegation']?.values)
const evidence = computed(() => drafts.entries['/workspace/collaboration/evidence']?.values)
const header = computed(() => goal.value?.协同目标 || '待填写协同目标')
const jobs = computed(() => {
  const raw: unknown = JSON.parse(props.values['协同子任务'] || '[]')
  return Array.isArray(raw) && raw.length ? raw as Values[] :
    [Object.fromEntries(props.page.fields.map(label => [label,props.values[label] || '']))]
})
function sync(next:Values[]) {
  active.value = Math.min(active.value, next.length - 1)
  const first = Object.fromEntries(props.page.fields.map(label => [label,next[0]?.[label] || '']))
  emit('update',{ ...first, 协同子任务: JSON.stringify(next) })
}
function apply(fields: Values) {
  sync(jobs.value.map((job,index) => index === active.value ? {...job,...fields} : job))
}
function add() {
  if (jobs.value.length >= 12) return
  const next = [...jobs.value,{}]
  active.value = next.length - 1
  sync(next)
}
function remove() {
  if (!window.confirm('移除选中的子任务草稿？')) return
  sync(jobs.value.filter((_,i)=>i!==active.value))
}
</script>
<template>
  <section class="v3-primary team-board">
    <div class="title">
      <h2>协作成员</h2>
      <button type="button" :disabled="jobs.length >= 12" @click="add">＋ 添加子任务</button>
    </div>
    <div class="tree">
      <RouterLink class="node root" to="/workspace/collaboration/orchestration">
        <strong>总助手</strong><small>计划草稿</small><p>{{ header }}</p>
      </RouterLink>
      <div class="branches">
        <button type="button" v-for="(job,i) in jobs" :key="i" :aria-pressed="active === i" class="node"
          @click="active = i">
          <strong>{{ job.执行助手 || '子任务 ' + (i+1) }}</strong>
          <small>{{ job.子任务名称 ? '草稿' : '待分工' }}</small>
          <p>{{ job.子任务名称 || '选择此项编辑任务分工' }}</p>
          <span>{{ job.依赖 ? '依赖 · ' + job.依赖 : '设置输入与输出　›' }}</span>
        </button>
      </div>
      <RouterLink class="node root" to="/workspace/collaboration/summary">
        <strong>结果汇总</strong><small>未执行</small>
        <p>已编排 {{ jobs.filter(j => j.子任务名称?.trim()).length }} 项任务，点击核对汇总范围。</p>
      </RouterLink>
    </div>
  </section>
  <aside class="v3-inspector detail-rail team-side">
    <h2>共享黑板</h2>
    <RouterLink class="board-item" to="/workspace/collaboration/evidence">
      <strong>{{ evidence?.证据名称 || '核对证据' }}</strong><p>{{ evidence?.核查说明 || '添加证据名称、来源及核查说明　›' }}</p>
    </RouterLink>
    <details open>
      <summary>子任务 {{ active + 1 }}　·　编辑分工</summary>
      <div class="bench-actions">
        <button type="button" v-if="delegation?.委派对象 && !jobs[active].执行助手" @click="apply({执行助手:delegation.委派对象})">带入委派对象</button>
        <button type="button" v-if="jobs.length > 1" @click="remove">移除子任务</button>
      </div>
      <DraftFields :fields="page.fields" :values="jobs[active]" @update="apply" />
    </details>
    <slot />
  </aside>
</template>
<style scoped>
.title{display:flex;gap:12px;align-items:start;justify-content:space-between;flex-wrap:wrap}
.team-board{background:var(--bg)}
.team-side{background:var(--surface)}
.tree{display:grid;gap:clamp(36px,4.7vw,120px);padding:clamp(18px,1vw,25px) 1.5%}
.branches{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:clamp(20px,2vw,52px);position:relative}
.branches:before,.branches:after{content:"";position:absolute;left:25%;right:25%;height:clamp(18px,2.35vw,60px);border:2px solid var(--border);border-bottom:0}
.branches:before{bottom:100%}
.branches:after{transform:scaleY(-1);top:100%}
.node{display:block;position:relative;min-width:0;text-align:left;color:var(--ink);background:var(--surface);border:1px solid var(--border);border-radius:18px;min-height:clamp(148px,8.2vw,210px);padding:clamp(18px,1.33vw,34px);overflow-wrap:anywhere}
.node strong{font-size:1.1em}
.node small{float:right;padding:4px 12px;border-radius:8px;background:var(--accent-bg);color:var(--brand)}
.node p,.board-item p{margin:24px 0 0;color:var(--muted);line-height:1.6}
.node span{display:block;margin-top:32px;color:var(--brand)}
.node[aria-pressed=true]{border-color:var(--brand)}
.node.root{width:54%;margin:auto;min-height:clamp(130px,6.1vw,156px)}
.node.root:after{content:"";position:absolute;left:50%;height:clamp(18px,2.35vw,60px);top:100%;border-left:2px solid var(--border)}
.node.root:last-child:after{top:auto;bottom:100%}
.board-item{border-radius:16px;border:1px solid var(--border);padding:24px;color:var(--ink)}
details{margin:28px 0}summary{cursor:pointer;font-weight:600}
.team-side :deep(.bench-stack){gap:12px;grid-template-columns:repeat(2,minmax(0,1fr));margin-top:24px}
.team-side :deep(.bench-stack label input){min-height:46px;padding:9px 15px;margin-top:6px}
@media(max-width:740px){.branches,.team-side :deep(.bench-stack){grid-template-columns:1fr}.node.root{width:100%}.branches:before,.branches:after{left:50%;right:auto}}
</style>
