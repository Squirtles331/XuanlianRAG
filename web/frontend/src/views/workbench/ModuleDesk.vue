<script setup lang="ts">
import { computed, ref } from 'vue'
import { Tab, TabGroup, TabList, TabPanel, TabPanels } from '@headlessui/vue'
import { moduleAt, pageAt, type ProductPage } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
import { records } from '@/config/records'
import { operationFor } from '@/config/operations'
import OperationContext from './OperationContext.vue'
import RecordTimeline from './RecordTimeline.vue'
import ApprovalSheet from './ApprovalSheet.vue'
import ModuleLinks from './ModuleLinks.vue'
import BusinessList from './BusinessList.vue'

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const search = ref('')
const context = computed(() => operationFor(props.page))
const isList = computed(() => props.page.kind === 'list')
const groups: Record<string, [string,string,string[]]> = {
  'home/todo': ['我的待办', '待办分派', ['home/reviews','tasks/queue','templates/independent']],
  'home/reviews': ['我的审核待办','审核任务',['home/attachments','templates/independent','templates/signatures']],
  'account/security': ['账号安全','企业身份',['account/password','account/authenticator','account/devices','account/security-history']],
  'results/directory': ['项目成果','正式成果',['results/preview','results/versions','results/publish','results/authorize']],
  'tasks/queue': ['我的任务','任务运行',['tasks/run','tasks/resume','tasks/verify','tasks/reconcile']],
  'agents/directory': ['项目智能体','助手管理',['agents/create','agents/configure','agents/evaluate','agents/publish']],
  'workflows/directory': ['工作流列表','流程管理',['workflows/create','workflows/canvas','workflows/compare','workflows/publish']],
  'capabilities/directory': ['工业资产','资产管理',['capabilities/register','capabilities/formula','capabilities/share','capabilities/subscribe']],
  'feedback/queue': ['反馈与持续改进','反馈处理',['questions/feedback','feedback/review','feedback/redaction','feedback/cases']],
  'governance/overview': ['平台运行概览','服务运行状态',['governance/models','governance/quota','governance/permissions','governance/audit']],
}
const key = props.page.group + '/' + props.page.slug
const record = records[key]
const group = computed(() => groups[key])
const children = computed(() => {
  const pages = moduleAt.get(props.page.domain)!.pages
  if (record) return record[2].map(slug => pages.find(item => item.slug === slug)!)
  if (group.value) return group.value[2].map(key => pageAt.get('/workspace/' + key)!)
  const before = pages.slice(0, pages.indexOf(props.page)).reverse()
  return before.filter(item => item.fields.length && !['guest','login','locked'].includes(item.kind)).slice(0,2)
})
const entries = computed(() => drafts.recent.filter(item => {
  const current = pageAt.get(item.path)
  return current && (['B01','B12'].includes(props.page.domain) || current.domain === props.page.domain ||
    (props.page.domain === 'B18' && item.path.endsWith('questions/feedback'))) &&
    (current.title + Object.values(item.values).join(' ')).includes(search.value.trim())
}))
const detail = computed(() => {
  if (record) return record[1]
  if (context.value && props.page.kind === 'records') return ['申请对象','当前状态','申请调整为','影响范围']
  if (props.page.kind === 'confirm') return ['申请编号','生效范围','复核人','授权依据','执行时间']
  if (props.page.domain === 'B12') return ['任务编号','当前步骤','待办角色','截止时间']
  if (props.page.domain === 'B10') return ['成果名称','版本','签核结果','可见范围']
  if (props.page.domain === 'B17') return ['模型网关','知识索引','统计范围','预警对象']
  if (props.page.domain === 'A01') return ['账号','来源设备','记录时间']
  if (props.page.domain === 'B18') return ['评分','归因','分派','处理范围']
  if (props.page.domain === 'B03') return ['文件名称','文件版本','处理进度','最近更新']
  return ['对象名称','当前版本','处理状态','更新时间']
})
</script>
<template>
  <div class="v3-split">
    <RecordTimeline v-if="record" :page="page" :related="children" :record="record" />
    <BusinessList v-else-if="isList && page.domain !== 'A01'" :page="page" :related="children" />
    <template v-else-if="context?.links.length">
      <ApprovalSheet :page="page" />
      <aside class="v3-inspector detail-rail">
        <h2>{{ page.kind === 'confirm' ? '执行确认' : '申请详情' }}</h2>
        <dl class="rail-list">
          <template v-for="field in detail.slice(0,4)" :key="field">
            <dt>{{ field }}</dt><dd>{{ drafts.entries[context.sources[0].path]?.values[field] || '未获取' }}</dd>
          </template>
        </dl>
        <p class="rail-note" :class="{ caution: page.kind === 'confirm' }">
          {{ page.kind === 'confirm' ? '执行前必须重新检查版本、实时权限与审批有效期。当前没有可执行的审批记录。' : '查询服务尚未接通。本次登录中的申请草稿不会改变项目状态。' }}
        </p>
        <div class="rail-actions">
          <RouterLink class="button" :to="context.sources[0].path">查看申请内容</RouterLink>
          <button v-if="page.kind === 'confirm'" class="primary" disabled>{{ page.title }}</button>
          <RouterLink v-else class="button primary" :to="context.links[1].path">查看复核依据</RouterLink>
        </div>
      </aside>
    </template>
    <template v-else>
    <section class="v3-primary">
      <h2 v-if="!context">{{ group?.[0] ?? page.title }}</h2>
      <OperationContext v-if="context" :page="page" />
      <template v-else-if="page.kind === 'metrics'">
        <p class="bench-note">当前服务没有返回平台运行指标。</p>
        <div class="metric-grid">
          <div v-for="metric in ['正在运行','待人工确认','检索服务','剩余额度']" :key="metric">
            <span>{{ metric }}</span><strong>暂无数据</strong>
          </div>
        </div>
        <h3>请求量与失败数</h3>
        <p class="trend-empty">等待服务端提供趋势数据</p>
      </template>
      <template v-else-if="isList">
        <p class="bench-note">可在本次登录中处理草稿。正式记录以服务端返回的结果为准。</p>
        <div class="bench-grid">
          <RouterLink v-for="item in children" :key="item.path" class="bench-tile" :to="item.path">
            <strong>{{ item.title }}</strong>
            <span>{{ item.fields.slice(0,3).join(' · ') || item.moduleName }}</span>
            <span class="bench-link">{{ drafts.entries[item.path] ? '继续编辑' : '打开' }}　↗</span>
          </RouterLink>
        </div>
        <RouterLink v-if="page.domain === 'B14' && drafts.workflow" class="bench-resume" to="/workspace/workflows/canvas">继续编辑流程草稿　→</RouterLink>
        <RouterLink v-if="page.domain === 'B10' && drafts.material" class="bench-resume" to="/workspace/results/preview">打开材料草稿　→</RouterLink>
      </template>
      <template v-else>
        <p class="bench-note">{{ page.moduleName }}　/　{{ page.title }}</p>
        <div class="bench-notice" role="status">
          <h3>{{ page.kind === 'confirm' ? '等待已复核的申请' : '暂无可核对的服务端记录' }}</h3>
          <p>当前服务尚未提供“{{ page.title }}”的查询接口。不能据此判断处理结果。</p>
        </div>
        <RouterLink v-for="item in children" :key="item.path" class="button related" :to="item.path">{{ item.title }}</RouterLink>
      </template>
      <TabGroup v-if="!context && page.kind !== 'metrics'">
        <TabList class="bench-tabs">
          <Tab>本次草稿</Tab><Tab>项目记录</Tab>
        </TabList>
        <TabPanels>
          <TabPanel>
            <input type="search" v-model="search" placeholder="筛选本次草稿" aria-label="筛选本次草稿" maxlength="100">
            <div class="bench-lines">
              <RouterLink v-for="item in entries" :key="item.path" :to="item.path">
                <strong>{{ pageAt.get(item.path)?.title }}</strong>
                <span>{{ new Date(item.edited).toLocaleString('zh-CN') }}</span>
              </RouterLink>
            </div>
            <p v-if="!entries.length" class="bench-note">{{ search ? '没有匹配的草稿。' : '暂无本次登录保存的表单草稿。' }}</p>
          </TabPanel>
          <TabPanel><p class="bench-note">当前服务未开放{{ page.title }}的项目记录。</p></TabPanel>
        </TabPanels>
      </TabGroup>
    </section>
    <aside class="v3-inspector">
      <h2>{{ record?.[0] ?? group?.[1] ?? (page.kind === 'confirm' ? '执行确认' : context ? '申请详情' : '记录详情') }}</h2>
      <dl class="bench-summary">
        <template v-for="field in detail" :key="field"><dt>{{ field }}</dt><dd>未获取</dd></template>
      </dl>
      <button v-if="page.kind === 'confirm'" class="primary" disabled>{{ page.title }}</button>
      <ModuleLinks :page="page" />
    </aside>
    </template>
  </div>
</template>
<style scoped>
.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,194px),1fr));gap:20px;margin-block:40px 60px}
.metric-grid>div{padding:24px;background:var(--bg);border-radius:12px;color:var(--muted)}
.metric-grid strong{display:block;color:var(--text);font-size:1.4em;margin-top:12px}
.trend-empty{min-height:260px;display:grid;place-items:center;border-block:1px solid var(--border);color:var(--muted)}
.bench-resume{display:inline-block;margin-top:18px}
.related{margin-right:14px;margin-bottom:12px}
</style>
