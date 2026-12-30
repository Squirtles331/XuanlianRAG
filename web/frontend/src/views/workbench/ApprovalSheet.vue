<script setup lang="ts">
import { computed, ref } from 'vue'
import { applicationByPath, operationFor } from '@/config/operations'
import type { ProductPage } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const context = computed(() => operationFor(props.page)!)
const flow = computed(() => applicationByPath.get(props.page.path)!)
const source = computed(() => flow.value.source)
const values = computed(() => drafts.entries[source.value.path]?.values)
const review = computed(() => flow.value.stages.find(step => step.kind === 'review')!)
const notes = computed(() => drafts.entries[review.value.path]?.values)
const inspect = ref(false)
const subject = computed(() => ({
  'knowledge/share': '知识共享', 'agents/publish': '助手发布', 'agents/rollback': '助手回滚',
  'workflows/publish': '流程发布', 'workflows/rollback': '流程回滚', 'capabilities/share': '指标共享',
  'capabilities/subscribe': '订阅升级', 'governance/rollback': '治理回滚', 'feedback/share': '策略灰度', 'feedback/cases': '用例入库',
} as Record<string,string>)[source.value.group + '/' + source.value.slug])
const progress = computed(() => props.page.kind === 'records')
const confirm = computed(() => props.page.kind === 'confirm')
const returned = computed(() => props.page.kind === 'form')
const phase = computed(() => progress.value ? '处理进度' : confirm.value ? '执行前检查' : returned.value ? '审核意见与补充要求' : '复核依据')
const requested = computed(() => source.value.fields.map(k => values.value?.[k]).filter(v => v?.trim()).join(' · '))
const hints = computed(() => {
  if (progress.value) return [requested.value || '核对申请对象、目标和使用范围。', '申请人与审核人须分别核实身份和变更依据。', '确认审批、版本与当前授权条件仍然有效。', '查询申请单和实际生效记录，结果未知时避免重复执行。']
  if (confirm.value) return ['检查独立审核结论、申请单号和有效期。', '对照已审核的版本和本次变更目标。', '重新校验执行人、当前资源和授权边界。']
  if (returned.value) return [notes.value?.['复核说明'] ? '意见草稿 · ' + notes.value['复核说明'] : '没有收到独立审核人退回的意见。', '核实需要补齐的依据及对应版本。', requested.value || '待核对原申请。', '修订后需要重新审核，旧结论不会自动沿用。']
  return context.value.checks.map((label, index) => {
    const field = source.value.fields[index]
    if (values.value?.[label]) return '申请草稿 · ' + values.value[label]
    return field && values.value?.[field] ? '草稿中的' + field + ' · ' + values.value[field] : '待查阅' + subject.value + '的' + label + '，与申请原文核对。'
  })
})
</script>
<template>
  <section class="v3-primary operation" :class="[page.kind, { 'has-banner': progress || returned }]">
    <div v-if="progress || returned" class="request-banner">
      <span>{{ returned ? '待核对记录' : '未获取进度' }}</span>
      <h2>{{ subject }}{{ returned ? ' · 退回补充' : '申请' }}</h2>
      <p>{{ values ? '下方显示本次申请草稿。尚未提交到项目。' : '暂无服务端申请记录。可先填写申请内容，核对相关版本和影响范围。' }}</p>
    </div>
    <template v-else>
      <h2>{{ confirm ? '确认将变更应用到授权范围？' : subject + ' · ' + review.title }}</h2>
      <p class="lead">{{ confirm ? '执行前请核对当前状态和审批目标。没有有效审批及实时权限时不可执行。' : '核对申请涉及的对象、版本与范围，复核意见仅留在本次登录中。' }}</p>
      <div class="request-contrast">
        <div><span>{{ confirm ? '当前' : '当前生效' }}</span><strong>等待服务端记录</strong><small v-if="confirm">尚未核验</small></div>
        <div><span>{{ confirm ? '确认后' : '本次申请' }}</span>
          <strong>{{ requested || '待填写申请内容' }}</strong><small v-if="confirm">以有效审批为准</small>
        </div>
      </div>
    </template>
    <header>
      <h3>{{ phase }}</h3>
      <button type="button" class="text-button" :aria-expanded="inspect" @click="inspect = !inspect">{{ inspect ? '收起原文' : '申请原文' }}</button>
    </header>
    <div v-if="inspect" class="request-details">
      <dl><template v-for="field in source.fields" :key="field"><dt>{{ field }}</dt><dd>{{ values?.[field] || '待填写' }}</dd></template></dl>
      <RouterLink :to="source.path">编辑申请草稿</RouterLink>
    </div>
    <ol>
      <li v-for="(check,index) in context.checks" :key="check">
        <span v-if="progress" class="serial">0{{ index + 1 }}</span>
        <div><strong>{{ check }}</strong><p>{{ hints[index] }}</p></div>
        <span class="tag">{{ progress ? '进度未知' : confirm ? '未核验' : '待核对' }}</span>
      </li>
    </ol>
    <footer v-if="page.kind === 'review'">
      <strong>适用范围　/　{{ subject }}</strong>
      <p>{{ requested || '原申请未提交。对草稿的修改不会产生签核记录。' }}</p>
    </footer>
    <nav aria-label="申请相关页面">
      <RouterLink :to="source.path">申请内容</RouterLink>
      <RouterLink v-for="step in context.links" :key="step.path" :to="step.path">{{ step.title }}</RouterLink>
    </nav>
  </section>
</template>
<style scoped>
.operation{--soft-rail:light-dark(#f6f8fb,var(--bg));color:var(--ink);font-size:clamp(15px,.75vw,19px);overflow-wrap:anywhere}
.operation p{color:var(--muted);margin:0;white-space:pre-wrap}
.operation h2{margin:0 0 clamp(14px,1vw,26px)}
.request-banner{background:light-dark(#fff3e7,var(--warning-bg));padding:clamp(18px,1.33vw,34px) clamp(20px,1.5vw,38px);min-height:clamp(180px,10.5vw,269px);border-radius:18px}
.request-banner>span,.tag,.serial{display:inline-block;border-radius:9px;padding:7px 16px;background:var(--surface);font-size:clamp(14px,.68vw,17px);color:var(--warning)}
.request-banner h2{margin:clamp(18px,1.2vw,31px) 0 clamp(12px,.8vw,21px)}
.request-contrast{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:clamp(28px,2.18vw,56px);background:var(--soft-rail);border-radius:14px;padding:clamp(18px,1.04vw,27px) 0;min-height:clamp(130px,6.45vw,165px)}
.request-contrast>div{min-width:0;padding:0 clamp(18px,1.25vw,32px);display:grid;align-content:start;gap:18px}
.request-contrast>div+div{border-left:1px solid var(--border);color:var(--brand)}
.request-contrast span,.request-contrast small{font-size:.9em;color:var(--muted)}
.request-contrast strong{font-size:1.28em}
.confirm .request-contrast{min-height:clamp(180px,9.5vw,243px);padding-block:clamp(22px,1.45vw,37px)}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:clamp(28px,2.4vw,62px) 0 16px}
header h3{font-size:clamp(21px,1vw,26px);margin:0}
header button{font-size:1em}
.request-details,footer{background:var(--accent-bg);border-radius:14px;padding:clamp(16px,1vw,26px)}
.request-details dd{margin:6px 0 16px}
ol{padding:0;margin:0;list-style:none}
.review ol{border-top:1px solid var(--border);padding-top:15px}
li{display:flex;align-items:center;gap:clamp(14px,1.2vw,31px);min-height:clamp(100px,5.75vw,147px);padding-block:14px;border-bottom:1px solid light-dark(#e6e6e6,var(--border))}
li>div{min-width:0;flex:1}
li strong{font-size:1.15em}
li p,footer p{margin-top:14px}
.tag,.serial{background:var(--soft-rail);color:var(--muted);flex:none;text-align:center}
.tag{min-width:clamp(74px,6.4vw,164px)}
.records .tag{background:none}
footer{margin-top:clamp(20px,1.45vw,37px)}
nav{display:flex;flex-wrap:wrap;gap:12px 24px;margin-top:28px;font-size:.92em}
[aria-current=page]{color:var(--ink);font-weight:600}
@media(max-width:600px){.request-contrast{grid-template-columns:1fr}.request-contrast>div+div{border-left:none;padding-top:12px}.serial{display:none}.tag{min-width:0;padding:6px 10px}li{align-items:start}header{flex-wrap:wrap}}
</style>
