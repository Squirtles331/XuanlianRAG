<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { pageAt, type ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'

const props = defineProps<{ page: ProductPage; related: ProductPage[] }>()
const drafts = useDrafts()
const findFeatures = inject<(domain?: string) => void>('findFeatures')!
const domain = props.page.domain
const key = props.page.group + '/' + props.page.slug
const search = ref('')
const filter = ref('全部')
const selected = ref('')
const configs: Record<string,[string,string,string,string,string[]]> = {
  'home/todo': ['待处理','事项摘要','核对本次填写的内容，或前往对应工作区继续处理。','服务尚未返回待办分派和截止时间。',['home/exceptions','templates/submit']],
  'home/reviews': ['待我核对的材料','报告核对','仅展示本次准备的送审材料与复核草稿。','审核必须由有权人员独立完成。保存草稿不会签核材料。',['templates/submit','templates/revise']],
  'results/directory': ['项目成果','成果信息','查看材料正文和发布准备稿，核对交付范围。','正式成果须经审核和签核。草稿不代表已发布或可下载。',['writing/create','results/blockers']],
  'tasks/queue': ['我的任务','任务详情','按任务标识查找恢复、核查和调度草稿。','未取得服务端运行状态。提交结果不明确时请先核查回执。',['tasks/retry','tasks/reschedule']],
  'agents/directory': ['项目智能体','助手详情','按名称查找本次配置的助手，核对试问和评测范围。','配置草稿不会启用助手，也不会调用模型。',['agents/sandbox','agents/regression']],
  'workflows/directory': ['工作流列表','流程详情','核对本次流程、画布与版本差异。','画布保存在当前浏览器内。发布前需要校验与审批。',['workflows/validate','workflows/releases']],
  'capabilities/directory': ['工业能力目录','资产信息','按资产名称、类型或用途查找。','下列分类用于定位相关操作。资产登记草稿不会改变共享和订阅范围。',[]],
  'feedback/queue': ['反馈与持续改进','本次反馈','按问题类型、评分或归因内容查找反馈。','反馈内容需要核实和脱敏，未提交的草稿不会进入公共用例。',['feedback/failure','feedback/tracking']],
}
const [heading, detail, description, hint, extra] = configs[key]
const assetTypes = [
  ['术语','定义与适用情境','register'], ['专业事实字典','范围、单位和来源','register'],
  ['指标公式','公式与计算检查','formula'], ['业务规则','条件与执行标准','register'],
  ['技能','输入、输出与适用范围','register'], ['工具','执行条件与调用记录','register'],
  ['诊断评估方法','问题与评估基准','register'], ['材料模板','章节结构与必填字段','../templates/templates'],
  ['审核规则','问题等级与依据要求','../templates/rules'], ['案例','脱敏记录与应用建议','../feedback/cases'],
  ['评测数据集','样本与检查基准','../agents/evaluate'], ['记忆偏好','记忆范围及使用限制','../preferences/preferences'],
]
const isAsset = domain === 'B16'
const isCard = domain === 'B13' || isAsset
const fields = ['标题','成果名称','助手名称','流程名称','资产名称','任务标识','异常类型','问题类型','失败类型','用例名称','名称','目标']
interface Row {
  id: string
  path: string
  title: string
  type: string
  summary: string
  values: Values
  edited?: number
}
const local = computed(() => {
  const rows: Row[] = []
  for (const draft of drafts.recent) {
    const item = pageAt.get(draft.path)
    if (!item || item.domain === 'A01') continue
    const relevant = key === 'home/todo' || (key === 'home/reviews' && (item.domain === 'B09' || item.kind === 'review'))
      || (domain === 'B10' && item.domain === 'B08') || (domain === 'B18' && item.path === '/workspace/questions/feedback')
      || (key !== 'home/reviews' && item.domain === domain)
    if (!relevant) continue
    const name = fields.map(field => draft.values[field]?.trim()).find(Boolean)
    rows.push({ id:draft.path, path:draft.path, title:name || item.title, type:'本次草稿',
      summary:[item.moduleName, item.title, new Date(draft.edited).toLocaleString('zh-CN')].join(' · '),
      values:draft.values, edited:draft.edited })
  }
  // 正文和画布由独立编辑器维护。列表只展示入口，不解析或保存内部快照。
  if (drafts.material && (domain === 'B10' || domain === 'B01')) {
    rows.unshift({ id:'material', path:'/workspace/results/preview', type:'本次草稿',
      title:drafts.entries['/workspace/writing/create']?.values.标题 || '材料正文', summary:'本机材料 · 可预览', values:{ 查看方式:'只读预览' } })
  }
  if (drafts.workflow && (domain === 'B14' || key === 'home/todo')) {
    rows.unshift({ id:'workflow', path:'/workspace/workflows/canvas', type:'本次草稿',
      title:drafts.entries['/workspace/workflows/create']?.values.流程名称 || '流程画布', summary:'本机流程 · 可继续编辑', values:{ 编辑范围:'当前画布' } })
  }
  return rows
})
const options = computed<Row[]>(() => {
  if (isAsset) return assetTypes.map(([title,summary,link],index) => ({
    id:'asset-' + index, title, type:'资产类型', summary, values:{ 分类:title, 用途:summary },
    path:'/workspace/' + (link.startsWith('../') ? link.slice(3) : 'capabilities/' + link),
  }))
  return [...props.related,...extra.map(path => pageAt.get('/workspace/' + path)!)]
    .filter(item => item && !local.value.some(row => row.path === item.path))
    .map(item => ({
      id:item.path, title:item.title, type:'业务入口', path:item.path,
      summary:item.fields.slice(0,3).join(' · ') || item.moduleName,
      values:{ 所属模块:item.moduleName, 核对内容:item.fields.join('、') || item.title },
    }))
})
const filters = ['全部','本次草稿',isAsset ? '资产类型' : '业务入口','项目记录']
const rows = computed(() => {
  const query = search.value.trim().toLowerCase()
  return [...local.value,...options.value].filter(row => (filter.value === '全部' || row.type === filter.value)
    && (!query || [row.title,row.summary,...Object.values(row.values)].join(' ').toLowerCase().includes(query)))
})
const active = computed(() => rows.value.find(row => row.id === selected.value) ?? rows.value[0])
const expanded = ref(false)
const todoSummary = computed(() => {
  const row = active.value
  if (!row) return []
  const form = row.values
  const source = pageAt.get(row.path)
  return [
    ['所属模块', source?.moduleName || '工作台'],
    ['核对内容', form.送审内容 || form.核对范围 || form.核对内容 || row.title],
    ['接收方', form.接收方 || form.接收岗位 || form.独立审核人 || '未提供'],
    ['操作范围', form.作用范围 || form.使用范围 || form.适用范围 || source?.title || '未提供'],
    ['截止时间', form.截止时间 || form.截止日期 || '未取得项目期限'],
  ]
})
const metadata = computed(() => {
  const row = active.value
  if (!row) return []
  const values = Object.entries(row.values).filter(([,value]) => value?.trim())
  if (row.edited) values.unshift(['最近编辑',new Date(row.edited).toLocaleString('zh-CN')])
  return values
})
</script>

<template>
  <template v-if="key === 'home/todo'">
    <section class="v3-primary todo">
      <h2>待处理事项</h2>
      <div class="todo-tools">
        <span>本次草稿 {{ local.length }} 份</span>
        <select v-model="filter" aria-label="记录范围" @change="selected = ''">
          <option v-for="item in filters" :key="item">{{ item }}</option>
        </select>
        <input type="search" aria-label="筛选本次草稿" v-model="search" maxlength="100" placeholder="搜索事项或草稿">
        <button v-if="rows.length > 4" type="button" class="text-button" :aria-expanded="expanded"
          @click="expanded = !expanded; selected = ''">{{ expanded ? '收起列表' : '显示全部 ' + rows.length + ' 项' }}</button>
      </div>
      <div class="todo-items directory-items" :class="{ expanded }">
        <p v-if="filter === '项目记录'" role="status">当前服务未返回项目待办。请在原项目核实分派情况。</p>
        <p v-else-if="!rows.length" role="status">{{ search ? '没有符合条件的记录。' : '本次登录还没有相关草稿。' }}</p>
        <button v-for="row in expanded ? rows : rows.slice(0,4)" :key="row.id" type="button" :aria-pressed="active?.id === row.id"
          aria-controls="directory-detail" @click="selected = row.id">
          <span>{{ pageAt.get(row.path)?.moduleName }}</span>
          <strong>{{ row.title }}</strong>
          <span>{{ row.summary }}</span>
          <small>{{ row.type }}</small>
        </button>
      </div>
      <RouterLink class="todo-expired" to="/workspace/tasks/expired">查看已过期的待办 <span>›</span></RouterLink>
    </section>
    <aside id="directory-detail" class="v3-inspector todo todo-detail">
      <h2>{{ active?.type === '本次草稿' ? '草稿摘要' : '审批摘要' }}</h2>
      <div class="todo-note" role="status">
        <strong>当前未取得待办分派记录</strong>
        <p>仅展示本次草稿和业务入口。打开详情不会触发审批或外发。</p>
      </div>
      <dl v-if="active">
        <div v-for="[name,value] in todoSummary" :key="name"><dt>{{ name }}</dt><dd>{{ value }}</dd></div>
      </dl>
      <p v-else class="bench-note">选择可用条目后查看详情。</p>
      <p>请在原项目核实申请人、操作范围与截止时间。</p>
      <div class="todo-actions">
        <button type="button" @click="findFeatures(domain)">全部功能</button>
        <RouterLink v-if="active" class="button primary" :to="active.path">
          {{ active.type === '本次草稿' ? '打开本次草稿' : '进入' + active.title }}
        </RouterLink>
        <button v-else type="button" @click="filter = '全部'; search = ''">查看全部</button>
      </div>
    </aside>
  </template>
  <template v-else>
  <section class="v3-primary directory">
    <h2>{{ heading }}</h2>
    <p class="bench-note">{{ description }}</p>
    <div class="tools">
      <input type="search" aria-label="筛选本次草稿" v-model="search" placeholder="搜索名称、类型或草稿内容" maxlength="100">
      <button type="button" @click="findFeatures(domain)">全部功能</button>
    </div>
    <div class="filters" role="group" aria-label="记录范围">
      <button v-for="label in filters" :key="label" :aria-pressed="filter === label"
        @click="filter = label; selected = ''">{{ label }}<span v-if="label === '本次草稿'">{{ local.length }}</span></button>
    </div>
    <p v-if="filter === '项目记录'" class="bench-note" role="status">当前服务未提供{{ page.title }}的项目记录，无法确认处理状态。</p>
    <div v-else-if="!rows.length" class="bench-note" role="status">
      {{ search ? '没有符合条件的记录。' : '本次登录还没有相关草稿。' }}
      <button class="text-button" @click="search = ''; filter = '全部'">查看全部</button>
    </div>
    <div v-else class="directory-items" :class="{ cards:isCard, types:isAsset }">
      <button v-for="row in rows" :key="row.id" :aria-pressed="active?.id === row.id" aria-controls="directory-detail" @click="selected = row.id">
        <strong>{{ row.title }}</strong><span>{{ row.summary }}</span>
        <small :class="row.type === '本次草稿' ? 'info' : 'muted'">{{ row.type }}</small>
      </button>
    </div>
    <p v-if="rows.length" class="bench-note" aria-live="polite">共 {{ rows.length }} 项，含 {{ rows.filter(row => row.type === '本次草稿').length }} 份草稿。</p>
  </section>
  <aside id="directory-detail" class="v3-inspector directory-detail">
    <h2>{{ detail }}</h2>
    <template v-if="active">
      <h3>{{ active.title }}</h3>
      <dl class="rail-list">
        <template v-for="[name,value] in metadata" :key="name">
          <dt>{{ name }}</dt><dd>{{ value }}</dd>
        </template>
      </dl>
    </template>
    <p v-else class="bench-note">选择左侧条目后查看详情。</p>
    <p class="rail-note" :class="{ caution:domain !== 'B13' }">{{ hint }}</p>
    <div class="rail-actions">
      <RouterLink v-if="related[0] && active?.path !== related[0].path" class="button" :to="related[0].path">{{ related[0].title }}</RouterLink>
      <RouterLink v-if="active" class="button primary" :to="active.path">
        {{ active.type === '本次草稿' ? '打开本次草稿' : pageAt.get(active.path)?.title || '打开' }}
      </RouterLink>
      <button v-else @click="findFeatures(domain)">查看全部功能</button>
    </div>
  </aside>
  </template>
</template>

<style scoped>
.tools{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.tools input{flex:1 1 240px;min-width:0}
.filters{display:flex;flex-wrap:wrap;gap:4px clamp(14px,1.4vw,36px);border-bottom:1px solid var(--border);margin:clamp(14px,.95vw,24px) 0 clamp(18px,1.25vw,32px)}
.filters button{padding:10px 0 15px;border:none;background:none;border-radius:0;color:var(--muted)}
.filters button[aria-pressed=true]{color:var(--brand);box-shadow:inset 0 -3px var(--brand)}
.directory-items button{display:grid;grid-template-columns:minmax(0,1fr) auto;align-content:center;justify-items:start;gap:12px;width:100%;min-height:clamp(104px,6.64vw,170px);padding:clamp(16px,1vw,26px);border:0;border-radius:0;border-bottom:1px solid light-dark(#e6e6e6,var(--border));text-align:left}
.directory-items strong{font-size:clamp(17px,.9vw,23px);display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.directory-items span{font-size:clamp(14px,.74vw,19px);color:var(--muted);font-weight:400}
.directory-items small{grid-column:2;grid-row:1/3;align-self:center;padding:8px 16px;border-radius:8px}
.directory-items button[aria-pressed=true]{background:light-dark(#f6f8fb,var(--bg));border-radius:12px}
.cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:clamp(14px,.94vw,24px)}
.cards.types{grid-template-columns:repeat(3,minmax(0,1fr))}
.cards button{grid-template-columns:minmax(0,1fr);align-content:space-between;border-radius:12px;border:1px solid var(--border);min-height:clamp(166px,8.1vw,208px)}
.cards:not(.types) button{min-height:clamp(184px,10.3vw,264px)}
.cards button[aria-pressed=true]{background:var(--accent-bg);color:var(--brand);border-color:var(--brand)}
.cards small{grid-row:auto;grid-column:1;padding:0;font-size:clamp(14px,.65vw,17px)}
.directory-detail{display:flex;flex-direction:column}
.directory-detail h3{margin:16px 0 32px}
.directory-detail .rail-list{max-height:49dvh;overflow:auto}
@media(min-width:1200px){
  .directory{display:flex;flex-direction:column;height:max(680px,calc(100dvh - var(--bar-height) - var(--head-height) - 2 * var(--panel-inset,0px)))}
  .directory-items{min-height:0;overflow:auto;flex:1;padding:3px;align-content:start}
  .directory>p:last-child{margin:12px 0 0}
  .directory h2{margin-bottom:4px}
  .directory .bench-note{margin-block:8px 18px}
  .directory .filters{margin-block:14px}
}
@media(max-width:1280px){.cards.types{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:640px){.cards,.cards.types,.directory-items button{grid-template-columns:minmax(0,1fr)}.directory-items small{grid-column:1;grid-row:auto;padding:4px 0}.cards:not(.types) button,.cards button{min-height:134px}}
.todo{--rule:light-dark(#e6e6e6,var(--border));font-size:clamp(15px,.664vw,17px);display:flex;flex-direction:column}
.todo.v3-primary h2,.todo.v3-inspector h2{margin:0;color:var(--text);font-size:clamp(20px,.94vw,24px);border:0;padding:0}
.todo-tools{display:flex;align-items:center;gap:clamp(10px,1.2vw,30px);flex-wrap:wrap;color:var(--muted);padding:clamp(14px,.625vw,16px) 0 clamp(18px,1vw,26px);border-bottom:1px solid var(--rule)}
.todo-tools :is(input,select){min-height:36px;padding:6px 10px;border-color:transparent;background:transparent}
.todo-tools input{width:min(100%,280px)}
.todo-tools .text-button{margin-left:auto}
.todo-tools :is(input,select):hover{border-color:var(--border)}
.todo .todo-items{padding:0;margin:clamp(14px,.86vw,22px) clamp(-21px,-.82vw,-8px) 0;flex:none;overflow:auto;max-height:clamp(370px,24vw,614px);min-height:clamp(325px,22.3vw,571px)}
.todo .todo-items.expanded{max-height:70dvh}
.todo-items button{grid-template-columns:minmax(0,17.96%) minmax(0,1fr) minmax(104px,15.46%);align-items:start;align-content:center;gap:clamp(8px,.78vw,20px) 0;min-height:clamp(96px,5.27vw,135px);margin-bottom:clamp(6px,.39vw,10px);padding:14px clamp(14px,.98vw,25px);border-color:var(--rule)}
.todo-items button[aria-pressed=true]{background:light-dark(#eef3ff,var(--accent-bg));border-color:transparent}
.todo-items button span{color:var(--muted);font-size:clamp(14px,.625vw,16px);padding-right:10px}
.todo-items button span:nth-of-type(2){grid-column:2}
.todo-items button strong{font-size:clamp(16px,.78vw,20px)}
.todo-items button small{grid-row:1/3;grid-column:3;justify-self:stretch;text-align:center;padding:clamp(7px,.47vw,12px) 4px;background:light-dark(#eef3ff,var(--accent-bg));color:var(--brand);font-size:clamp(14px,.625vw,16px)}
.todo-items button[aria-pressed=true] small,.todo-note{background:light-dark(#fff5e8,var(--warning-bg));color:light-dark(#a25616,var(--warning))}
.todo-expired{display:flex;justify-content:space-between;background:var(--bg);color:var(--text);border-radius:8px;padding:clamp(12px,.59vw,15px) 20px;margin:clamp(32px,6.9vw,177px) 0 0}
.todo-note{border-radius:12px;padding:clamp(16px,.78vw,20px) clamp(16px,.86vw,22px);margin:clamp(20px,1.41vw,36px) 0 0;min-height:clamp(108px,4.61vw,118px)}
.todo-note p{margin:10px 0 0}
.todo-detail dl{margin:clamp(18px,.98vw,25px) 0 clamp(28px,2.5vw,64px);max-height:clamp(420px,22.5vw,576px);overflow:auto}
.todo-detail dl div{display:grid;grid-template-columns:minmax(0,27.1%) minmax(0,1fr);align-items:center;padding:12px 0;min-height:clamp(78px,4.14vw,106px);border-bottom:1px solid var(--rule)}
.todo-detail dt,.todo-detail>p{color:var(--muted)}
.todo-detail dd{margin:0;font-size:clamp(15px,.703vw,18px);font-weight:500}
.todo-actions{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:clamp(10px,.625vw,16px);margin:auto 0 clamp(8px,.625vw,16px);padding-top:30px}
.todo-actions>*{min-width:min(100%,clamp(138px,8.79vw,225px));min-height:clamp(46px,2.23vw,57px);font-size:clamp(14px,.625vw,16px)}
@media(max-width:720px){
  .todo-items button{grid-template-columns:minmax(0,1fr) auto;gap:6px}
  .todo-items button small{grid-column:2;grid-row:1/3;padding:8px}
  .todo-items button strong{grid-column:1}
  .todo-items button span:nth-of-type(2){grid-column:1/-1}
  .todo-detail dl div{grid-template-columns:minmax(0,1fr);gap:8px}
  .todo-actions>*{flex:auto}
}
</style>
