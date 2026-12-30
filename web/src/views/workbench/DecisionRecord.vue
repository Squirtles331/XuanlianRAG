<script setup lang="ts">
import { computed } from 'vue'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import { pageAt, type ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { estimate } from './calculations'

const props = defineProps<{page: ProductPage; values: Values}>()
const emit = defineEmits<{ update: [patch:Values] }>()
const drafts = useDrafts()
const key = props.page.group + '/' + props.page.slug
const config:Record<string, [string, string, string, [string,string,string][]]> = {
  'planning/confirm':['路线确认前核对','确认前请检查任务排期、预算假设和风险措施。','plan',[
    ['任务安排','planning/roadmap','阶段名称'],['预算说明','planning/budget','预算依据'],['风险措施','planning/risks','处理']]],
  'collaboration/budget':['核对剩余预算','预算由执行服务统一核算。本页只能调整拟执行的任务范围。','stop',[
    ['根任务预算','collaboration/orchestration','预算上限'],['新增查询','collaboration/plan','子任务名称'],['可选处理','collaboration/adjust','调整说明']]],
  'governance/pause':['灰度暂停核查','保留在途任务的绑定记录。暂停扩量前需核实影响范围。','warn',[
    ['流量控制','governance/rollout','灰度范围'],['失败记录','governance/audit','处置方式'],['稳定策略','governance/rollback','回滚目标']]],
  'governance/rollback':['恢复稳定策略前核对','先确认目标版本与授权范围。回滚请求需经独立复核。','plan',[
    ['依赖校验','governance/pause','回滚目标'],['绑定切换','governance/pause','范围'],['历史任务','tasks/run','任务编号'],['后续检查','governance/audit','处置方式']]],
  'feedback/cases':['回归集入库准备','完成脱敏与独立复核后，样例才可加入回归集。','plan',[
    ['脱敏检查','feedback/redaction','问题'],['来源分组','feedback/redaction','样例组'],['预期答案','feedback/redaction','预期结果'],['实验安排','feedback/experiment','实验名称']]],
}
const [title, note, tone, records] = config[key]
const rows = computed(() => records.map(([name, route, field]) => {
  const path = '/workspace/' + route
  const source = drafts.entries[path]?.values
  const detail = source && route === 'planning/budget' ? estimate(source).value : source?.[field]
  return {name,path,field,detail,heading:pageAt.get(path)?.title}
}))
const tasks = computed(() => {
  const plan = drafts.entries['/workspace/collaboration/plan']?.values
  const items:Values[] = JSON.parse(plan?.协同子任务 || '[]')
  return items.map((job,i) => job.子任务名称 && (i+1)+' · '+job.子任务名称).filter(Boolean)
})
function assign(name:string, target:string) {
  const keep = new Set((props.values.保留任务 || '').split('、').filter(Boolean))
  const drop = new Set((props.values.移除任务 || '').split('、').filter(Boolean))
  keep.delete(name)
  drop.delete(name)
  if (target==='保留任务') keep.add(name)
  if (target==='移除任务') drop.add(name)
  emit('update',{保留任务:[...keep].join('、'),移除任务:[...drop].join('、')})
}
</script>
<template>
  <div class="operation decision">
    <section class="lead" :class="tone">
      <small>待核实　/　未获取项目回执</small>
      <h2>{{ title }}</h2>
      <p>{{ note }}</p>
    </section>
    <h3>处理记录</h3>
    <Disclosure v-for="row in rows" :key="row.name" as="section">
      <DisclosureButton type="button" class="step">
        <span><strong>{{ row.name }}</strong><span>{{ row.heading }}　/　{{ row.field }}</span></span>
        <small>{{ row.detail ? '本次草稿' : '待核对' }}</small>
      </DisclosureButton>
      <DisclosurePanel class="info">
        <p>{{ row.detail || '暂无可引用的草稿。项目结果尚未获取。' }}</p>
        <RouterLink :to="row.path">查看{{ row.heading }}　›</RouterLink>
        <button v-if="key==='governance/rollback' && row.detail && row.field==='回滚目标'" type="button"
          @click="emit('update',{回滚目标:row.detail})">带入回滚目标</button>
        <button v-if="key==='feedback/cases' && row.detail && row.name!=='实验安排'" type="button"
          @click="emit('update',{[row.name==='脱敏检查'?'脱敏内容':row.name]:row.detail})">带入{{ row.field }}</button>
      </DisclosurePanel>
    </Disclosure>
    <div v-if="key==='collaboration/budget' && tasks.length" class="tasks">
      <h3>调整协同计划范围</h3>
      <div v-for="task in tasks" :key="task" class="bench-between">
        <span>{{ task }}</span>
        <div class="bench-actions">
          <button v-for="target in ['保留任务','移除任务']" :key="target" type="button"
            :aria-pressed="values[target]?.split('、').includes(task) || false" @click="assign(task,target)">{{ target }}</button>
        </div>
      </div>
    </div>
  </div>
</template>
<style scoped>
.lead{padding:clamp(18px,1.5vw,38px);min-height:clamp(185px,10.51vw,269px);background:light-dark(#e7f6ef,var(--success-bg));border-radius:18px}
.lead.warn{background:light-dark(#fff3e0,var(--warning-bg))}
.lead.stop{background:light-dark(#fdeceb,var(--error-bg))}
.lead small,.step small{font-size:clamp(14px,.7vw,18px);padding:7px 20px;border-radius:9px;color:var(--label)}
.decision .lead h2{margin:clamp(18px,1.4vw,36px) 0 0}
.lead p,.step span span{font-size:clamp(15px,.704vw,18px);color:var(--muted);line-height:1.65;margin:18px 0 0;display:block}
h3{font-size:clamp(18px,.98vw,25px);margin:clamp(28px,3vw,77px) 0 clamp(22px,1.55vw,40px)}
.step{width:100%;text-align:left;border-radius:0;padding:15px 0;border:none;border-bottom:1px solid var(--border);min-height:clamp(95px,5.9vw,151px);display:flex;justify-content:space-between;gap:12px}
.step small{min-width:min(34%,190px);text-align:center;background:var(--bg)}
.info{padding:20px;background:var(--bg);white-space:pre-wrap}
.info button{margin-inline:16px}
.tasks [aria-pressed=true]{color:var(--brand);background:var(--accent-bg)}
</style>
