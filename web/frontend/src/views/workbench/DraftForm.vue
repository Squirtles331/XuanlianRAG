<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { applicationByPath, operationFor, optionsByPath } from '@/config/operations'
import { checkpoints } from '@/config/checkpoints'
import ExportReview from './ExportReview.vue'
import TaskRetry from './TaskRetry.vue'
import AgentRollback from './AgentRollback.vue'
import ExperimentChart from './ExperimentChart.vue'
import AgentStudio from './AgentStudio.vue'
import ProofTable from './ProofTable.vue'
import PreferenceSource from './PreferenceSource.vue'
import SubmissionCheck from './SubmissionCheck.vue'
import DecisionRecord from './DecisionRecord.vue'
import PublicationCheck from './PublicationCheck.vue'
import SourceCheck from './SourceCheck.vue'
import ChecklistReview from './ChecklistReview.vue'
import DraftFields from './DraftFields.vue'
import TeamPlan from './TeamPlan.vue'
import PermissionMatrix from './PermissionMatrix.vue'
import FeedbackReview from './FeedbackReview.vue'
import PaperEvidence from './PaperEvidence.vue'
import PhasePlanner from './PhasePlanner.vue'
import VersionCheck from './VersionCheck.vue'
import OperationContext from './OperationContext.vue'
import { type ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import ApprovalSheet from './ApprovalSheet.vue'
import ModuleLinks from './ModuleLinks.vue'

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const workspace = useWorkspace()
const saved = computed(() => drafts.entries[props.page.path]?.values)
const values = reactive<Values>({ ...saved.value })
const revision = ref(0)
const notice = ref('')
const error = ref('')
const context = computed(() => operationFor(props.page))
const flow = computed(() => applicationByPath.get(props.page.path))
const key = props.page.group + '/' + props.page.slug
const decisionTitles:Record<string,string> = {
  'planning/confirm':'转入材料编写','governance/pause':'处置措施','governance/rollback':'回滚记录',
  'feedback/cases':'用例信息','collaboration/budget':'缩小范围',
}
const experiment = key === 'feedback/experiment'
const agentRollback = key === 'agents/rollback'
const proofread = key === 'knowledge/proofread'
const preference = key === 'preferences/sources'
const decision = decisionTitles[key]
const submission = ['diagnostics/submit','workflows/publish','governance/reapply','results/void'].includes(key)
const pairedDetail = proofread || submission || ['knowledge/publish-review','knowledge/rollback','workflows/rollback'].includes(key)
const adjudication = key === 'collaboration/decision'
const checkpoint = checkpoints[key]
const sourcePair = ['questions/conflicts','questions/feedback','analysis/facts'].includes(key)
const feedback = ['feedback/review','feedback/redaction'].includes(key)
const options = optionsByPath[key]
const paper = ['planning/review','analysis/document','templates/revise','capabilities/formula'].includes(key)
const matrix = key === 'governance/permissions'
const plan = key === 'collaboration/plan'
const roadmap = key === 'planning/roadmap'
const versions = ['knowledge/rollback','workflows/rollback','workflows/compare','workflows/diff','capabilities/subscribe'].includes(key)
const sideTitle = computed(() => {
  if (experiment) return '结果审查'
  if (agentRollback) return '回滚申请'
  if (key === 'workflows/diff') return '候选摘要'
  if (proofread) return '当前操作'
  if (preference) return '修正偏好'
  if (decision) return decision
  if (key === 'knowledge/publish-review') return '发布范围确认'
  if (adjudication) return '负责人裁定'
  if (sourcePair) return key === 'questions/feedback' ? '提交纠错' : key === 'analysis/facts' ? '事实核对' : '澄清统计口径'
  if (checkpoint) return checkpoint.action
  if (matrix) return values.申请角色 || '项目顾问'
  if (paper) return ({'planning/review':'顾问复核','analysis/document':'提取字段','templates/revise':'回复审核人','capabilities/formula':'版本比较'} as Record<string,string>)[key]
  if (feedback) return props.page.slug === 'review' ? '生成回归用例' : '入库检查'
  if (roadmap) return '阶段排期'
  if (versions) return props.page.slug === 'rollback' ? '回滚审批' : '版本信息'
  if (isReview.value) return '审核意见'
  return split?.[1] ?? (options ? props.page.title : '草稿摘要')
})
const fields = computed(() => {
  const labels = [...props.page.fields]
  if (flow.value && props.page.kind === 'review') labels.unshift('审核结论')
  if (options && !labels.includes(options[1])) labels.unshift(options[1])
  return labels
})
const splitAt: Record<string, [number,string]> = {
  'agents/create': [4,'资源绑定'], 'workflows/create': [4,'复制范围'], 'capabilities/formula': [2,'版本比较'],
  'feedback/share': [4,'共享范围'], 'diagnostics/scope': [4,'填报范围'], 'planning/roadmap': [3,'排期与依赖'],
  'knowledge/share': [2,'授权范围'], 'analysis/profile': [4,'现场情况'], 'templates/templates': [4,'版本与审核'],
}
const split = splitAt[key]
const sideFields = computed(() => {
  if (experiment) return ['对照版本','候选版本','数据范围','实验名称']
  if (agentRollback) return ['当前版本','适用范围','审批角色']
  if (preference) return fields.value
  if (proofread) return ['原文位置','校对说明']
  if (key === 'results/void') return ['成果编号']
  if (key === 'governance/reapply') return ['申请原因']
  if (adjudication) return fields.value.slice(4)
  if (decision) return fields.value
  if (sourcePair) return fields.value.filter(field => !['来源一','来源二','原回答','引用片段','建议修正'].includes(field))
  if (checkpoint && key === 'analysis/profile') return fields.value.slice(4)
  if (checkpoint || roadmap || versions || (paper && key !== 'capabilities/formula')) return fields.value
  if (matrix) return fields.value.filter(field => field !== '权限')
  if (context.value || options) return fields.value.filter(field => field !== options?.[1])
  return split ? fields.value.slice(split[0]) : []
})
const mainFields = computed(() => fields.value.filter(field => !sideFields.value.includes(field)))
function update(patch: Values) {
  if (key==='results/void' && !('核对范围' in patch)) values.核对范围 = ''
  Object.assign(values,patch)
  if (roadmap && !('分期计划' in patch)) {
    const stages:Values[] = JSON.parse(values.分期计划 || '[]')
    const index = Number(values.当前阶段 || 0)
    stages[index] = Object.fromEntries(fields.value.map(field => [field,values[field] || '']))
    values.分期计划 = JSON.stringify(stages)
  }
  clearNotice()
}
const isReview = computed(() => props.page.kind === 'review')
const changed = computed(() => [...new Set([...Object.keys(values), ...Object.keys(saved.value ?? {})])].some(key => (values[key] || '') !== (saved.value?.[key] || '')))
const completed = computed(() => fields.value.filter(key => values[key]?.trim()).length)
const next: Record<string, [string, string]> = {
  '/workspace/feedback/experiment': ['分析失败样例', '/workspace/feedback/failure'],
  '/workspace/workflows/diff': ['继续发布检查', '/workspace/workflows/publish'],
  '/workspace/planning/confirm': ['整理建设方案', '/workspace/writing/create'],
  '/workspace/collaboration/budget': ['调整协同计划', '/workspace/collaboration/adjust'],
  '/workspace/governance/pause': ['核对回滚申请', '/workspace/governance/rollback'],
  '/workspace/feedback/review': ['预览脱敏样例', '/workspace/feedback/redaction'],
  '/workspace/feedback/redaction': ['整理入库草稿', '/workspace/feedback/cases'],
  '/workspace/knowledge/proofread': ['预览校对切片', '/workspace/knowledge/chunks'],
  '/workspace/agents/configure': ['准备版本评测', '/workspace/agents/evaluate'],
  '/workspace/collaboration/orchestration': ['预览委派', '/workspace/collaboration/delegation'],
  '/workspace/collaboration/delegation': ['制定协同计划', '/workspace/collaboration/plan'],
  '/workspace/analysis/candidates': ['核对事实', '/workspace/analysis/facts'],
  '/workspace/workflows/create': ['打开节点画布', '/workspace/workflows/canvas'],
  '/workspace/writing/create': ['编辑提纲', '/workspace/writing/outline'],
  '/workspace/diagnostics/scope': ['核实设备数据', '/workspace/diagnostics/devices'],
  '/workspace/planning/gaps': ['编排建设任务', '/workspace/planning/roadmap'],
  '/workspace/planning/roadmap': ['预算测算', '/workspace/planning/budget'],
  '/workspace/documents/versions': ['返回资料文件夹', '/workspace/documents/folders'],
  '/workspace/agents/create': ['配置与试问', '/workspace/agents/configure'],
  '/workspace/capabilities/register': ['查看资产目录', '/workspace/capabilities/directory'],
  '/workspace/questions/feedback': ['反馈队列', '/workspace/feedback/queue'],
}
const follow = computed(() => {
  if (flow.value?.source.path === props.page.path) return ['查看申请进度', flow.value.stages[0].path]
  return next[props.page.path]
})
const actionLabel = computed(() => {
  if (props.page.kind === 'confirm') return '确认路线'
  if (isReview.value) return '提交复核意见'
  if (props.page.domain === 'B09') return '提交审核'
  if (props.page.domain === 'B18' || props.page.slug === 'feedback') return '提交反馈'
  if (props.page.slug === 'publish') return '提交发布申请'
  if (props.page.slug === 'rollback') return '申请回滚'
  if (props.page.slug === 'create') return '提交创建'
  if (props.page.domain === 'A01') return '保存更改'
  return '提交至项目'
})
function clearNotice() { notice.value = ''; error.value = '' }
function save() {
  clearNotice()
  if (!workspace.authenticated || workspace.accessBlocked) return
  if (!Object.values(values).some(v => v?.trim())) { error.value = '请先填写草稿内容。'; return }
  const before = (values.当前版本 || values.原版本 || values.对照版本)?.trim()
  const after = (values.目标版本 || values.回滚目标 || values.待发布版本 || values.候选版本)?.trim()
  if ((versions || experiment || agentRollback) && before && before === after) {
    error.value = '当前版本和目标版本相同，请先核对。'
    return
  }
  if (roadmap) {
    const stages:Values[] = JSON.parse(values.分期计划 || '[]')
    if (stages.some(s => s.开始日期 && s.截止日期 && s.开始日期 > s.截止日期)) {
      error.value = '请先修正路线中日期倒置的阶段。'
      return
    }
  }
  if (values['开始日期'] && values['截止日期'] && values['开始日期'] > values['截止日期']) {
    error.value = '截止日期不能早于开始日期。'
    return
  }
  if (isReview.value && !feedback && !['复核说明','意见','复审意见','裁定说明','处理方式'].some(field => values[field]?.trim())) {
    error.value = '请填写复核意见或处理说明。'
    return
  }
  drafts.save(props.page.path, values)
  notice.value = '草稿已保留在本次登录中，未写入项目。'
}
function discard() {
  if (!window.confirm('清空本页草稿和未保存内容？')) return
  drafts.discard(props.page.path)
  for (const key of Object.keys(values)) delete values[key]
  // 清空后同时丢弃子组件的选中阶段、撤销缓存及角色状态。
  revision.value++
  clearNotice()
}
onBeforeRouteLeave(() => !workspace.authenticated || workspace.accessBlocked || !changed.value ||
  window.confirm('有尚未保存的更改，离开后将丢失。继续离开？'))
</script>

<template>
  <form :key="revision" class="v3-split bench-form" @submit.prevent="save" @input="clearNotice">
    <component v-if="key==='tasks/retry' || key==='governance/export'" :is="key==='tasks/retry' ? TaskRetry : ExportReview" :page="page" :values="values" @update="update">
      <p v-if="notice" class="bench-success" role="status">{{ notice }}</p>
      <p v-if="error" class="bench-danger" role="alert">{{ error }}</p>
      <div class="rail-actions">
        <button type="button" disabled>{{ key==='tasks/retry' ? '重新检查并重试' : '提交复核意见' }}</button>
        <button class="primary" type="submit">保存草稿</button>
      </div>
      <button v-if="changed || saved" type="button" class="text-button" @click="discard">清空</button>
    </component>
    <AgentStudio v-else-if="key==='agents/configure' || key==='agents/evaluate'" :page="page" :values="values" @update="update">
      <p v-if="notice" class="bench-success" role="status">{{ notice }}</p>
      <p v-if="error" class="bench-danger" role="alert">{{ error }}</p>
      <div class="rail-actions">
        <button type="button" :disabled="!changed && !saved" @click="discard">清空草稿</button>
        <button type="submit" class="primary">保存草稿</button>
      </div>
      <RouterLink v-if="follow && saved && !changed" class="button follow-link" :to="follow[1]">{{ follow[0] }}　→</RouterLink>
    </AgentStudio>
    <TeamPlan v-else-if="plan" :page="page" :values="values" @update="update">
      <p class="rail-note caution">本次计划仅保留在登录会话中。委派和运行均未接通。</p>
      <p v-if="notice" class="bench-success" role="status">{{ notice }}</p>
      <p v-if="error" class="bench-danger" role="alert">{{ error }}</p>
      <div class="rail-actions">
        <RouterLink class="button" to="/workspace/collaboration/decision">查看裁定范围</RouterLink>
        <button type="submit" class="primary">保存草稿</button>
      </div>
    </TeamPlan>
    <template v-else>
    <ApprovalSheet v-if="context?.links.length" :page="page" />
    <section v-else class="v3-primary">
      <ProofTable v-if="proofread" :values="values" @update="update" />
      <PreferenceSource v-else-if="preference" :values="values" @update="update" />
      <SubmissionCheck v-else-if="submission" :page="page" :values="values" @update="update" />
      <DecisionRecord v-else-if="decision" :page="page" :values="values" @update="update" />
      <PublicationCheck v-else-if="key === 'knowledge/publish-review'" :page="page" :values="values" @update="update" />
      <div v-else-if="adjudication" class="operation adjudication">
        <h2>确认设备统计范围</h2>
        <p class="bench-note">核实原始依据后再决定需要重算的任务。原始资料不会被修改。</p>
        <DraftFields :fields="mainFields" :values="values" @update="update" />
        <p class="bench-note">黑板证据　{{ drafts.entries['/workspace/collaboration/evidence']?.values.核查说明 || '待核查' }}</p>
        <RouterLink to="/workspace/collaboration/evidence">核对黑板证据　›</RouterLink>
      </div>
      <SourceCheck v-else-if="sourcePair" :page="page" :values="values" @update="update" />
      <ChecklistReview v-else-if="checkpoint" :spec="checkpoint" :page="page" :values="values" @update="update" />
      <PaperEvidence v-else-if="paper" :page="page" :values="values" @update="update" />
      <PhasePlanner v-else-if="roadmap" :values="values" :fields="page.fields" @update="update" />
      <ExperimentChart v-else-if="experiment" :values="values" @update="update" />
      <AgentRollback v-else-if="agentRollback" :values="values" @update="update" />
      <VersionCheck v-else-if="versions" :values="values" :page="page" @update="update" />
      <PermissionMatrix v-else-if="matrix" :values="values" @update="update" />
      <FeedbackReview v-else-if="feedback" :page="page" :values="values" @update="update" />
      <OperationContext v-else-if="context" :page="page" />
      <template v-else>
        <h2>{{ options?.[0] ?? page.title }}</h2>
        <p class="bench-note">可保存本次登录的临时草稿。刷新或退出后清空。</p>
        <div v-if="options" class="bench-grid" role="group" :aria-label="options[1]">
          <button v-for="option in options[2]" :key="option" class="bench-tile" type="button"
            :aria-pressed="values[options[1]] === option" @click="update({ [options[1]]: option })">
            <strong>{{ option }}</strong>
            <span class="bench-link">{{ values[options[1]] === option ? '已选择' : '选择' }}</span>
          </button>
        </div>
        <template v-else>
          <DraftFields :fields="mainFields" :values="values" @update="update" />
        </template>
      </template>
    </section>
    <aside v-if="context?.links.length" class="v3-inspector detail-rail approval-rail">
      <h2>{{ isReview ? '审核意见' : '退回记录' }}</h2>
      <div class="rail-identity"><span>{{ isReview ? '审核身份' : '原申请' }}</span>
        <p>{{ isReview ? '独立审核岗位　/　待验证身份' : context.sources[0].title + '　/　未获取原单号' }}</p>
      </div>
      <DraftFields :fields="sideFields" :values="values" @update="update" />
      <p class="rail-note caution">草稿仅保留在本次登录中。{{ isReview ? '正式复核须由独立审核人核实依据，申请内容变化后需要重新审核。' : '请核对原申请与修订依据。当前不会重新提交。' }}</p>
      <p v-if="notice" class="bench-success" role="status">{{ notice }}</p>
      <p v-if="error" class="bench-danger" role="alert">{{ error }}</p>
      <div class="rail-actions">
        <button type="button" disabled>{{ actionLabel }}</button>
        <button class="primary" type="submit">保存草稿</button>
      </div>
      <button v-if="completed || saved" type="button" class="text-button" @click="discard">清空</button>
    </aside>
    <aside v-else class="v3-inspector detail-rail" :class="{'paired-detail':pairedDetail,compact:roadmap || preference || key==='capabilities/subscribe',destructive:key==='results/void'}">
      <h2>{{ sideTitle }}</h2>
      <p v-if="pairedDetail" class="intro" :class="{positive:versions || key==='diagnostics/submit'}">
        {{ proofread ? '选择原始位置，按行核实内容、单位与来源。保存后可预览切片。'
          : versions ? '请核对目标版本及依赖，回滚不会自动恢复历史权限。'
          : key==='knowledge/publish-review' ? '请核对发布范围与可访问项目。审核通过后仍须等待索引更新。'
          : key==='diagnostics/submit' ? '请核对设备范围、采用依据和独立复核人员。'
          : key==='workflows/publish' ? '当前在线版本不会因草稿变更而切换。'
          : key==='governance/reapply' ? '本次须重新申请授权，不能复用原申请的决定。'
          : '核对作废范围与历史记录后，仍须取得正式批准。' }}
      </p>
      <dl v-if="key==='governance/reapply'" class="paired-list">
        <template v-for="name in ['文件版本','接收范围','用途','准许字段']" :key="name"><dt>{{ name }}</dt><dd>{{ values[name] || '未填写' }}</dd></template>
      </dl>
      <DraftFields v-if="key === 'analysis/profile'" :fields="mainFields" :values="values" @update="update" />
      <DraftFields v-if="sideFields.length" :fields="sideFields" :values="values" @update="update" />
      <p v-if="agentRollback">目标版本　{{ values.目标版本 || '尚未填写' }}</p>
      <label v-if="key==='results/void'" class="bench-note"><input type="checkbox" :checked="values.核对范围==='已核对'" @change="update({核对范围:values.核对范围?'':'已核对'})"> 我已核对版本及分发范围，了解作废影响</label>
      <p v-if="matrix">拟申请权限　{{ values.权限 || '未选择' }}</p>
      <p v-if="!sideFields.length" class="bench-note">已填写 {{ completed }} / {{ fields.length }} 项</p>
      <progress v-if="!sideFields.length" :max="fields.length" :value="completed" aria-label="草稿填写进度"></progress>
      <dl v-if="completed && !sideFields.length" class="bench-summary">
        <template v-for="label in fields" :key="label">
          <template v-if="values[label]?.trim()">
            <dt>{{ label }}</dt><dd>{{ values[label] }}</dd>
          </template>
        </template>
      </dl>
      <p class="rail-note" :class="{caution:(isReview && !feedback && key !== 'knowledge/publish-review') || matrix || agentRollback || key === 'collaboration/budget', pending:experiment || (decision && key !== 'collaboration/budget')}">{{ feedback ? '审核通过后才能加入评测集。不会自动修改原始回答、企业事实或长期记忆。' : matrix ? '权限变更草稿不产生授权。原文读取和外发必须分别审核。' : '仅保留本次登录的草稿。提交、审批和执行服务尚未接通。' }}</p>
      <p v-if="notice" class="bench-success" role="status">{{ notice }}</p>
      <p v-if="error" class="bench-danger" role="alert">{{ error }}</p>
      <div class="rail-actions">
        <button type="button" disabled>{{ actionLabel }}</button>
        <button class="primary" type="submit">保存草稿</button>
      </div>
      <button type="button" v-if="changed || saved" class="text-button" @click="discard">清空</button>
      <RouterLink v-if="follow && saved && !changed" class="button follow-link" :to="follow[1]">{{ follow[0] }}　→</RouterLink>
      <details class="more-links"><summary>相关功能</summary><ModuleLinks :page="page" /></details>
    </aside>
    </template>
  </form>
</template>

<style scoped>
.v3-primary:has(.redacting){background:light-dark(#f6f8fb,var(--bg));padding:clamp(18px,1.875vw,48px) clamp(20px,3.125vw,80px)}
.workbench .paired-detail h2{font-size:clamp(19px,.98vw,25px);border:0;padding:0;margin-bottom:clamp(20px,1.56vw,40px)}
.paired-detail .intro{border-radius:12px;background:light-dark(#eaf1fd,var(--accent-bg));color:var(--brand);min-height:clamp(90px,5.94vw,152px);padding:clamp(18px,1.15vw,29px);font-size:clamp(15px,.7vw,18px);margin:0 0 15px}
.paired-detail .intro.positive{color:var(--label);background:light-dark(#e5f6ee,var(--success-bg))}
.paired-detail .rail-note{padding:10px 0;min-height:0;background:transparent;color:var(--muted);font-size:clamp(14px,.665vw,17px)}
.paired-detail .rail-actions{grid-template-columns:repeat(2,minmax(0,1fr));margin:24px 0 0;padding:24px 0 0}
.paired-list{display:grid;grid-template-columns:27fr 73fr;font-size:clamp(15px,.7vw,18px);margin:0 0 22px}
.paired-list>*{padding-block:18px;margin:0;border-bottom:1px solid var(--border)}
@media(min-width:1200px){
  .workbench .paired-detail :deep(.bench-stack){margin:0 0 20px;gap:0}
  .workbench .paired-detail :deep(.bench-stack label){display:grid;grid-template-columns:27fr minmax(0,73fr);align-items:center;gap:10px;padding:15px 0;border-bottom:1px solid var(--border)}
  .workbench .paired-detail :deep(.bench-stack label input),.workbench .paired-detail :deep(.bench-stack label textarea){margin:0;min-height:48px;font-size:18px;padding:10px 14px}
}
.paired-detail.destructive .intro{background:light-dark(#fff5e8,var(--warning-bg));color:var(--warning);min-height:clamp(90px,4.6vw,118px)}
.paired-detail.destructive :deep(.bench-stack){margin-top:clamp(20px,4vw,102px)}
.paired-detail.destructive :deep(.bench-stack label){display:block}
.paired-detail.destructive :deep(.bench-stack label input){display:block;width:100%}
.compact .rail-note{background:none;padding:6px 0;min-height:0;font-size:.85em}
@media(min-width:1800px){
  .workbench .compact h2{border:none;font-size:25px;padding:6px 0 0;margin-bottom:62px}
  .workbench .compact :deep(.bench-stack label){font-size:16px}
  .workbench .compact :deep(.bench-stack label input),.workbench .compact :deep(.bench-stack label textarea){min-height:58px;margin-top:14px;padding:12px 16px}
  .workbench .compact :deep(.bench-stack){gap:40px;margin-bottom:20px}
  .workbench .compact .rail-actions{padding:0;border:none;margin:24px 0}
  .workbench .compact .rail-actions button{min-height:55px}
  .workbench[data-feature="planning/roadmap"] .compact :deep(.bench-stack textarea){height:64px}
}
.rail-note.pending{color:var(--error);background:light-dark(#fdeceb,var(--error-bg))}
.adjudication :deep(.bench-stack){gap:clamp(24px,3.8vw,96px)}
.detail-rail :deep(.bench-stack){margin-bottom:clamp(26px,2.2vw,56px);gap:clamp(18px,1.24vw,32px)}
.detail-rail :deep(.bench-stack label){font-size:clamp(15px,.7vw,18px);color:var(--muted)}
.detail-rail :deep(.bench-stack label input){min-height:clamp(46px,2.46vw,63px)}
.more-links{font-size:.84em;color:var(--muted)}
.more-links summary{cursor:pointer}
.bench-form progress{width:100%;height:9px;accent-color:var(--brand)}
.bench-tile[aria-pressed="true"]{background:var(--accent-bg);border-color:var(--brand)}
.follow-link{width:100%;margin-top:20px}
</style>
