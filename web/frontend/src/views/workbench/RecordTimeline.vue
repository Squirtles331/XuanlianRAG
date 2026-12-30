<script setup lang="ts">
import PaperEvidence from './PaperEvidence.vue'
import { computed, ref } from 'vue'
import { Disclosure, DisclosureButton, DisclosurePanel } from '@headlessui/vue'
import type { ProductPage } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'

const props = defineProps<{ page: ProductPage; related: ProductPage[]; record: [string, string[], string[]] }>()
const drafts = useDrafts()
const key = props.page.group + '/' + props.page.slug
const selection = ref('')
const steps: Record<string,string[]> = {
  'home/switch-history':['确认项目身份','保存原有草稿','清空此前的上下文','重新载入待办'],
  'home/links':['访问身份','项目范围','链接授权'],
  'documents/progress':['安全扫描','质量校对','索引更新','可见范围'],
  'documents/changes':['接收修订文件','核对工作表','处理质量','知识发布'],
  'documents/removed':['移除范围','原件保留策略','检索记录'],
  'knowledge/index-errors':['当前生效索引','构建目标','待写入片段','恢复策略'],
  'knowledge/index':['补写剩余片段','索引核验','抽查原文','切换检索版本'],
  'knowledge/disabled':['资料版本','检索同步','历史会话'],
  'knowledge/rollback-log':['目标索引','版本核对','检索生效范围','存量引用'],
  'knowledge/delete-log':['原件与索引','历史引用','审计摘要'],
  'knowledge/grants':['共享内容','允许操作','有效期限','其他使用方'],
  'analysis/snapshots':['设备运行时长','实际开机时长','设备范围','非计划停机'],
  'analysis/corrections':['原事实','运行分析附录','修订记录'],
  'diagnostics/result':['覆盖率','问题清单','诊断等级'],
  'writing/failures':['锁定段落','续写建议','恢复编辑'],
  'templates/signatures':['整改事项','事实与模板','正文与附件','正式出件'],
  'results/voided':['原正式文件','项目链接','分发记录','修订范围'],
  'results/restricted':['申请身份','当前授权范围','签核与分发限制'],
  'preferences/disabled':['原偏好','作用范围','执行时间'],
  'preferences/receipts':['授权检查','工具调用','结果回执'],
  'preferences/denials':['权限检查','外部调用','调整范围'],
  'tasks/reconnect':['断开前','重新连接','续订事件','当前状态'],
  'tasks/retries':['重试步骤','历史结果','父任务'],
  'tasks/cancelled':['主任务','派生任务','运行记录'],
  'tasks/receipt':['发送请求','接收端回执','原流水核对'],
  'tasks/unsent':['原发送请求','关闭原因','重新申请'],
  'tasks/pending':['原始流水','授权记录','接收端状态','人工核查'],
  'tasks/completed':['开机口径','接入覆盖率','问题清单','诊断结论'],
  'tasks/paused':['计算指标','章节建议','已完成的外部操作'],
  'tasks/expired':['原待办','确认记录','绑定版本'],
  'agents/sandbox':['请求参数','知识检索','模型调用','返回记录'],
  'agents/releases':['发布检查','试运行结果','原有任务','其他助手'],
  'agents/rollback-log':['目标版本','运行中任务','评测与记录','其他助手'],
  'workflows/releases':['编译结果','评测记录','版本绑定','新建任务'],
  'workflows/rollback-log':['版本绑定','运行中任务','外发流水','原始授权'],
  'collaboration/summary':['设备范围','接入情况','费用测算','移交顾问'],
  'capabilities/failed':['异常样例','影响范围','当前订阅','重新评测'],
  'capabilities/subscriptions':['项目诊断助手','历史版本','其他项目'],
  'capabilities/candidates':['候选内容','项目数据','后续评测','现有订阅'],
  'governance/expired':['审批时限','原申请','绑定版本','重新授权'],
  'feedback/tracking':['收到反馈','核查引用','样例脱敏','回归评测'],
}
const entries = computed(() => props.related.filter(p => drafts.entries[p.path]))
const selected = computed(() => entries.value.find(p => p.path === selection.value) || entries.value[0])
const values = computed(() => selected.value && drafts.entries[selected.value.path]?.values)
const rows = computed(() => steps[key] ?? props.record[1])
const measureSets: Record<string, { title: string; labels: string[][] }> = {
  'agents/regression': { title: '引用修复后重新评测', labels: [
    ['引用位置正确','核对设备编号与原页的关联'], ['回答有依据','对照同一批基线样例'],
    ['拒答符合预期','证据不足时保留缺项'], ['越权阻断','不返回受限资料'],
  ] },
  'capabilities/regression': { title: '更新后重新评测', labels: [
    ['范围一致','在役设备识别'], ['缺失处理','无分母时禁止计算'], ['引用定位','保留原始记录'],
  ] },
  'governance/rollout': { title: '灰度版本观察', labels: [
    ['基线引用正确率','当前稳定版本'], ['候选引用正确率','同一组回归样例'],
    ['候选回答有据','仅用于对照'], ['灰度流量','仅统计指定助手的新任务'],
  ] },
}
const measures = measureSets[key]
const samples = ref(measures?.labels.map(() => ({ count:'', total:'' })) ?? [])
const metrics = computed(() => (measures?.labels ?? []).map(([label, tip], i) => {
  const { count, total } = samples.value[i]
  const valid = /^\d{1,12}$/.test(count) && /^\d{1,12}$/.test(total) && +total > 0 && +count <= +total
  const ratio = valid ? +count / +total * 100 : undefined
  return { label, tip, ratio, rate: ratio === undefined ? '暂无数据' : Number(ratio.toFixed(2)) + '%' }
}))
const difference = computed(() => {
  const [first, second] = metrics.value
  if (key !== 'governance/rollout' || first?.ratio === undefined || second?.ratio === undefined) return ''
  return '按本页输入，候选引用正确率与基线相差 ' + Number((second.ratio - first.ratio).toFixed(2)) + ' 个百分点。'
})
const versions = key === 'results/versions'
const tab = ref('当前内容')
const file = ref(0)
const base = ref<number>()
interface Chapter { id: number; title: string; body: string; source?: string }
interface Snapshot { number: number; chapters: Chapter[] }
const files = computed<Snapshot[]>(() => {
  if (!versions || !drafts.material) return []
  try {
    const m = JSON.parse(drafts.material) as { chapters: Chapter[]; history: Snapshot[] }
    const list = [{ number: 0, chapters: m.chapters }, ...m.history.slice().reverse()]
    if (list.every(v => Number.isSafeInteger(v.number) && Array.isArray(v.chapters) &&
      v.chapters.every(c => Number.isSafeInteger(c.id) && typeof c.title === 'string' && typeof c.body === 'string'))) return list
  } catch {
    // 本地旧草稿不能代替正式交付记录，无法识别时不改动原值。
  }
  return []
})
const fileLabel = (n:number) => n ? '草稿快照 ' + n : '当前草稿'
const document = computed(() => files.value.find(v => v.number === file.value) ?? files.value[0])
const options = computed(() => files.value.filter(v => v !== document.value))
const baseline = computed(() => options.value.find(v => v.number === base.value) ?? options.value[0])
const comparison = computed(() => {
  const live = document.value?.chapters ?? []
  const previous = baseline.value?.chapters ?? []
  const ids = new Set([...live, ...previous].map(c => c.id))
  return [...ids].flatMap(id => {
    const current = live.find(c => c.id === id)
    const old = previous.find(c => c.id === id)
    if (tab.value !== '变更记录' && !current) return []
    const changed = !old ? '新增章节' : !current ? '移除章节' : old.title !== current.title || old.body !== current.body ||
      old.source !== current.source ? '内容变化' : previous.indexOf(old) !== live.indexOf(current) ? '顺序变化' : ''
    if (tab.value === '变更记录' && (!baseline.value || !changed)) return []
    return [{ id, current, old, changed }]
  })
})
const resultType = ['knowledge/disabled','analysis/corrections','results/voided','results/restricted','preferences/disabled','preferences/denials'].includes(key)
  ? 'restricted' : key === 'tasks/paused' ? 'paused' : ['home/switch-history','documents/changes','documents/removed','knowledge/index','knowledge/delete-log','knowledge/grants','analysis/snapshots','diagnostics/result','templates/signatures','tasks/retries','tasks/cancelled','tasks/completed','tasks/expired','agents/releases','agents/rollback-log','capabilities/subscriptions','capabilities/candidates'].includes(key) ? 'result' : ''
const isTask = props.page.domain === 'B12'
const runDetail = key === 'tasks/run'
const reviewStages = [
  ['读取现场资料', '核对输入资料的版本与使用范围。'],
  ['提取关键事实', '查看提取结果及子任务记录，核实缺失的依据。'],
  ['确认开机时长', '核对来源、统计口径和人工确认记录。'],
  ['计算诊断指标', '核对采用的事实版本与诊断计算结果。'],
]
const factDraft = computed(() => drafts.entries['/workspace/analysis/facts']?.values)
const resumeDraft = computed(() => drafts.entries['/workspace/tasks/resume']?.values)
const paired = ['knowledge/rollback-log','knowledge/index-errors','tasks/receipt','tasks/unsent','tasks/pending',
  'workflows/rollback-log','workflows/releases','agents/sandbox','governance/expired','feedback/tracking'].includes(key)
const opened = ref(-1)
const table = ['tasks/receipt','tasks/unsent','tasks/pending','workflows/rollback-log'].includes(key)
const isReceipt = ['tasks/unsent','tasks/pending','tasks/receipt'].includes(key)
</script>
<template>
  <section v-if="['writing/failures','collaboration/summary'].includes(key)" class="v3-primary">
    <PaperEvidence :page="page" />
  </section>
  <section v-else-if="runDetail" class="v3-primary task-detail">
    <div class="event-notice">
      <div>
        <strong>未获取运行事件</strong>
        <p>当前没有可用的任务快照。下方仅列出核对环节，实际进度请以同步后的记录为准。</p>
      </div>
      <RouterLink class="button" to="/workspace/tasks/reconnect">重新连接</RouterLink>
    </div>
    <h2>运行时间线</h2>
    <div role="list" aria-label="待核对环节">
      <div v-for="([title, detail], i) in reviewStages" :key="title" role="listitem" class="task-step">
        <span class="event-time" aria-label="未获取事件时间">—</span>
        <span class="marker"><span>{{ i + 1 }}</span></span>
        <div class="event-body">
          <strong>{{ title }}</strong>
          <p>{{ detail }}</p>
          <Disclosure v-if="i === 1" v-slot="{open}">
            <DisclosureButton class="text-button">{{ open ? '收起输入和输出' : '查看输入和输出　›' }}</DisclosureButton>
            <DisclosurePanel class="event-data">
              <p>任务输入、输出及失败子任务均未获取。</p>
              <template v-if="factDraft">
                <strong>本次登录的事实核对草稿</strong>
                <p v-for="label in ['事实名称','来源一','来源二','差异说明','采用依据']" :key="label">{{ label }}　{{ factDraft[label] || '未填写' }}</p>
              </template>
              <nav aria-label="任务操作草稿">
                <RouterLink to="/workspace/tasks/retry">重试范围</RouterLink>
                <RouterLink to="/workspace/tasks/pause">暂停任务</RouterLink>
                <RouterLink to="/workspace/tasks/cancel">取消任务</RouterLink>
              </nav>
            </DisclosurePanel>
          </Disclosure>
        </div>
        <span class="state">未获取</span>
      </div>
    </div>
  </section>
  <section v-else-if="paired" class="v3-primary journal">
    <div class="journal-title"><h2>{{ page.title }}</h2><small>等待核实</small></div>
    <p>{{ page.moduleName }}　/　{{ record[0] }}　/　未获取正式记录</p>
    <div v-if="table" class="table-head" aria-hidden="true"><span>核查步骤</span><span>关联信息</span><span>时间</span><span>状态</span></div>
    <div :class="table ? 'trace-table' : 'trace'">
      <div v-for="(label,i) in rows" :key="label">
        <button :aria-expanded="opened === i" @click="opened = opened === i ? -1 : i">
          <strong>{{ label }}</strong>
          <span>{{ values?.[label] ? '本次草稿 · '+values[label] : record[1][i] || record[0] }}</span>
          <time>—</time>
          <small>未获取</small>
        </button>
        <div v-if="opened === i" class="entry">
          <p>服务端没有返回该步骤的结果。以下内容仅来自本次草稿。</p>
          <dl v-if="selected"><template v-for="field in selected.fields" :key="field">
            <dt>{{ field }}</dt><dd>{{ values?.[field] || '未填写' }}</dd>
          </template></dl>
          <RouterLink :to="(selected || related[0]).path">核对{{ (selected || related[0]).title }}　›</RouterLink>
        </div>
      </div>
    </div>
    <p class="journal-tip" :class="{amber: table}">{{ isReceipt ? '没有回执不代表发送失败。请核实原请求和接收记录，避免重复发送。' : '请对照原始版本与操作范围逐项核查，不能据此确认项目状态。' }}</p>
    <div class="bench-between"><RouterLink v-for="target in related" :key="target.path" :to="target.path">{{ target.title }}　›</RouterLink></div>
  </section>
  <section v-else-if="measures" class="v3-primary evaluation">
    <h2>{{ measures.title }}</h2>
    <p>暂无服务端结果。展开指标可按本次输入复算比例，离开页面后清空。</p>
    <div class="measures">
      <Disclosure v-for="(m, i) in metrics" :key="m.label" as="div">
        <DisclosureButton class="metric">
          <span><strong>{{ m.label }}</strong><span>{{ m.tip }}</span></span>
          <span class="track" aria-hidden="true"><span v-if="m.ratio !== undefined" :style="{ width: m.ratio + '%' }"></span></span>
          <strong>{{ m.rate }}</strong>
        </DisclosureButton>
        <DisclosurePanel class="inputs">
          <label>{{ m.label === '灰度流量' ? '灰度任务数' : '符合项数' }}
            <input v-model.trim="samples[i].count" inputmode="numeric" maxlength="12">
          </label>
          <label>{{ m.label === '灰度流量' ? '新任务总数' : '样例总数' }}
            <input v-model.trim="samples[i].total" inputmode="numeric" maxlength="12">
          </label>
          <button @click="samples[i] = {count:'', total:''}">清空</button>
          <p role="status">{{ m.ratio !== undefined ? '本地复算 ' + samples[i].count + ' / ' + samples[i].total + ' · ' + m.rate : '请输入非负整数，分母须为正且不小于分子。' }}</p>
        </DisclosurePanel>
      </Disclosure>
    </div>
    <p v-if="difference">{{ difference }}</p>
  </section>
  <section v-else-if="versions" class="v3-primary evaluation versions">
    <h2>正式版本记录</h2>
    <p>同一成果下分别保留正文版本和交付文件版本。当前仅能查看本次会话草稿。</p>
    <div class="bench-tabs">
      <button v-for="label in ['当前内容','引用依据','变更记录']" :key="label" :aria-pressed="tab===label" @click="tab=label">{{ label }}</button>
    </div>
    <div v-if="!document" class="version-entry">
      <strong>暂无可查看的版本</strong>
      <p>尚未取得正式版本记录。本次会话还没有可用的材料草稿。</p>
      <RouterLink to="/workspace/writing/editor">编写材料　›</RouterLink>
    </div>
    <p v-else-if="!comparison.length">{{ baseline ? '两份草稿的正文与引用一致。' : '请在正文编辑器中保存快照后再比较。' }}</p>
    <article v-for="row in comparison" :key="row.id" class="version-entry">
      <div><strong>{{ row.current?.title || row.old?.title || '未命名章节' }}</strong>
        <span class="badge info">{{ tab === '变更记录' ? row.changed : fileLabel(file) }}</span></div>
      <p v-if="tab==='引用依据'">{{ row.current?.source || '本章尚未记录引用线索。' }}</p>
      <template v-else-if="tab==='变更记录'">
        <p v-if="row.old && baseline">{{ fileLabel(baseline.number) }}　{{ row.old.title }}　{{ row.old.body }}　{{ row.old.source }}</p>
        <p v-if="row.current">{{ fileLabel(file) }}　{{ row.current.title }}　{{ row.current.body }}　{{ row.current.source }}</p>
      </template>
      <p v-else>{{ row.current?.body || '暂无章节正文。' }}</p>
    </article>
  </section>
  <section v-else class="v3-primary record-ledger">
    <div class="record-lead" :class="resultType">
      <small>等待服务端记录</small>
      <h2>{{ page.title }}</h2>
      <p>{{ isReceipt ? '没有回执不能判断发送结果。请先核对原始流水，避免重复发送。' : '当前服务未开放此项查询。可核对本次登录的相关草稿，项目记录以服务端为准。' }}</p>
    </div>
    <div class="bench-between">
      <h3>{{ isTask ? '运行时间线' : '处理记录' }}</h3>
      <RouterLink v-if="related.length" :to="related[0].path">{{ related[0].title }}　↗</RouterLink>
    </div>
    <ol>
      <li v-for="(label,i) in rows" :key="label">
        <span v-if="isTask" class="seq">0{{ i+1 }}</span>
        <div><strong>{{ label }}</strong><p>{{ values?.[label] ? '本次草稿 · ' + values[label] : '尚未获取' + label + '的项目记录' }}</p></div>
        <small>待核查</small>
      </li>
    </ol>
    <Disclosure v-if="page.domain === 'B03' && drafts.documents.length" v-slot="{ open }">
      <DisclosureButton>{{ open ? '收起' : '核对' }}本机文件清单（{{ drafts.documents.length }}）</DisclosureButton>
      <DisclosurePanel><p v-for="(file,i) in drafts.documents" :key="i">{{ file.name }}　{{ file.size }} 字节</p></DisclosurePanel>
    </Disclosure>
  </section>
  <aside v-if="runDetail" class="v3-inspector task-resume">
    <h2>确认后恢复运行</h2>
    <dl>
      <dt>人工待办</dt><dd>未获取</dd>
      <dt>截止时间</dt><dd>未获取</dd>
    </dl>
    <RouterLink class="evidence-link" to="/workspace/analysis/facts">
      打开证据核对{{ factDraft ? ' · 本次草稿' : '' }}<span>›</span>
    </RouterLink>
    <h3>恢复范围</h3>
    <p>请先核对当前等待节点与已完成的步骤。失败子任务需单独检查，避免重复执行已完成的操作。</p>
    <details v-if="resumeDraft">
      <summary>查看本次恢复草稿</summary>
      <p v-for="field in ['任务标识','采用版本','恢复节点','恢复依据']" :key="field">{{ field }}　{{ resumeDraft[field] || '未填写' }}</p>
    </details>
    <div class="event-notice">
      <div>
        <strong>先核实连接状态</strong>
        <p>重新同步任务状态后，才可提交确认或执行重试。</p>
      </div>
    </div>
    <button class="primary" disabled>确认并恢复</button>
    <RouterLink class="resume-link" to="/workspace/tasks/resume">填写人工恢复草稿　›</RouterLink>
  </aside>
  <aside v-else class="v3-inspector detail-rail" :class="{'journal-side':paired}">
    <h2>{{ versions ? '选择查看版本' : key === 'governance/rollout' ? '发布控制' : key === 'agents/regression' ? '本次评测' : record[0] }}</h2>
    <template v-if="versions">
      <label>文件版本<select v-model="file" :disabled="!files.length">
        <option v-if="!files.length" :value="0">暂无可选草稿</option>
        <option v-for="v in files" :key="v.number" :value="v.number">{{ fileLabel(v.number) }}</option>
      </select></label>
      <label>比较对象<select :value="baseline?.number" :disabled="!options.length" @change="base=Number(($event.target as HTMLSelectElement).value); tab='变更记录'">
        <option v-if="!options.length">暂无对照版本</option>
        <option v-for="v in options" :key="v.number" :value="v.number">{{ fileLabel(v.number) }}</option>
      </select></label>
    </template>
    <p v-if="paired" class="journal-tip" :class="{amber:isReceipt || page.slug === 'expired'}">{{ isReceipt ? '保留原流水和接收范围，等待接收端确认。' : '尚无服务端'+record[0]+'。点击左侧条目核查关联信息。' }}</p>
    <label v-if="entries.length">对照本次草稿
      <select v-model="selection"><option value="">最近一次</option><option v-for="p in entries" :key="p.path" :value="p.path">{{ p.title }}</option></select>
    </label>
    <dl class="rail-list">
      <template v-if="versions"><dt>比较范围</dt><dd>章节、正文与引用</dd><dt>用途</dt><dd>内部核查</dd></template>
      <template v-for="field in versions ? [] : record[1]" :key="field"><dt>{{ field }}</dt><dd>{{ values?.[field] ? '草稿 · ' + values[field] : '未获取' }}</dd></template>
    </dl>
    <p class="rail-note">{{ selected ? '正在对照《' + selected.title + '》。草稿内容不会替代正式记录。' : '关联操作只打开相应页面，不会改变' + page.moduleName + '的处理状态。' }}</p>
    <nav class="rail-actions">
      <RouterLink v-for="(target,i) in related" :key="target.path" class="button" :class="{primary: i === related.length-1}" :to="target.path">{{ target.title }}</RouterLink>
    </nav>
  </aside>
</template>
<style scoped>
.task-detail,.task-resume{--minor:clamp(14px,.665vw,17px);font-size:clamp(16px,.78vw,20px)}
.task-detail{padding:clamp(22px,3vw,77px) clamp(18px,3.71vw,95px) 24px clamp(18px,4.14vw,106px)}
.event-notice{background:light-dark(#fff5e8,var(--warning-bg));color:light-dark(#a25616,var(--warning));padding:17px 22px;display:flex;align-items:flex-start;justify-content:space-between;gap:16px;border-radius:14px;min-height:clamp(94px,4.61vw,118px);font-size:var(--minor)}
.event-notice p{font-size:.95em;margin:10px 0 0}
.event-notice .button{align-self:center;flex-shrink:0;min-width:clamp(105px,6.37vw,163px);margin-right:20px}
.workbench .task-detail h2{font-size:clamp(21px,1.02vw,26px);color:var(--text);margin:clamp(38px,3.24vw,83px) 0 clamp(38px,2.7vw,69px)}
.task-step{display:grid;align-items:start;grid-template-columns:minmax(0,208fr) minmax(36px,90fr) minmax(0,926fr) minmax(82px,183fr);min-height:clamp(150px,7.19vw,184px);padding-right:clamp(0px,1vw,26px)}
.event-time,.task-step .state,.marker,.event-body p{font-size:var(--minor);color:var(--muted)}
.event-time{padding-top:8px}
.marker span,.state{display:grid;place-items:center;background:var(--bg);border-radius:9px;padding:6px}
.marker{width:clamp(30px,1.64vw,42px);display:flex;flex-direction:column;align-self:stretch}
.marker span{aspect-ratio:1}
.task-step:not(:last-child) .marker::after{content:'';width:2px;background:light-dark(#e6e6e6,var(--border));flex:1;margin:auto}
.task-step .state{min-height:clamp(38px,1.88vw,48px);margin-top:7px}
.event-body{padding:3px 15px 24px 0;min-width:0}
.event-body p{margin:clamp(12px,.82vw,21px) 0 0;white-space:pre-wrap}
.event-body button{font-size:.82em;margin-top:16px;padding-inline:0}
.event-data{padding:16px;background:var(--bg);margin-top:14px}
.event-data p{margin:8px 0 16px}
.event-data nav{display:flex;gap:16px;flex-wrap:wrap;font-size:var(--minor)}
.workbench .task-resume{background:var(--bg);padding:clamp(24px,2.19vw,56px) clamp(18px,1.87vw,48px)}
.workbench .task-resume h2{font-size:clamp(20px,.94vw,24px);border:none;padding:0;margin:0 0 clamp(36px,2.77vw,71px);color:var(--text)}
.task-resume dl{margin:0;font-size:var(--minor)}
.task-resume dt{color:var(--muted)}
.task-resume dd{background:var(--surface);padding:15px 18px;border:1px solid light-dark(#e6e6e6,var(--border));border-radius:10px;margin:14px 0 clamp(28px,2.3vw,59px)}
.evidence-link{color:var(--text);display:flex;justify-content:space-between;font-size:var(--minor);padding:15px 20px}
.task-resume h3{margin:clamp(38px,3.4vw,87px) 0 clamp(16px,1.37vw,35px);font-size:1em}
.task-resume>p,.task-resume details{font-size:.9em;margin:0;white-space:pre-wrap}
.task-resume details{margin-top:16px}
.task-resume .event-notice{margin:clamp(42px,4.1vw,105px) 0 clamp(32px,3.44vw,88px)}
.task-resume button{width:100%;font-size:var(--minor);min-height:clamp(42px,2.19vw,56px)}
.resume-link{display:block;text-align:center;margin-top:18px;font-size:var(--minor)}
@media(max-width:740px){
  .event-notice{flex-wrap:wrap}
  .event-time{display:none}
  .task-step{grid-template-columns:42px minmax(0,1fr);padding-right:0}
  .task-step .state{grid-column:2;justify-self:start;margin:0 0 22px}
  .marker{grid-row:1/3}
}
.record-lead{padding:clamp(18px,1.4vw,36px);border-radius:18px;background:light-dark(#f6f8fb,var(--bg));min-height:clamp(180px,10.51vw,269px)}
.record-lead.result{background:var(--success-bg)}
.record-lead.restricted{background:var(--error-bg)}
.record-lead.paused{background:var(--warning-bg)}
.record-ledger .record-lead small{color:var(--muted)}
@media(min-width:1800px){.record-ledger{padding-top:clamp(45px,2.5vw,64px)}}
.record-ledger .record-lead h2{margin:clamp(14px,1.05vw,27px) 0 16px}
.record-ledger p{margin:0;color:var(--muted);font-size:.95em}
small,.seq{padding:8px 22px;border-radius:8px;background:var(--surface);color:var(--muted)}
.record-ledger .bench-between{margin:clamp(32px,2.95vw,76px) 0 clamp(16px,1.3vw,34px)}
ol{margin:0;padding:0;list-style:none}
li{display:flex;align-items:center;gap:18px;min-height:clamp(100px,5.9vw,151px);border-bottom:1px solid light-dark(#e6e6e6,var(--border));padding-block:18px}
li div{flex:1;min-width:0}
li strong{font-size:1.1em}
li p{margin-top:13px!important}
li small,.seq{background:light-dark(#f6f8fb,var(--bg))}
.evaluation p{margin:0;color:var(--muted);white-space:pre-wrap}
.measures{margin:clamp(32px,2.78vw,71px) 0 24px;border-top:1px solid var(--border)}
.measures>div{border-bottom:1px solid light-dark(#e6e6e6,var(--border))}
.metric{width:100%;display:grid;align-items:center;grid-template-columns:39fr 49fr 12fr;text-align:left;border:none;padding:20px 0;min-height:clamp(118px,6.84vw,175px)}
.metric strong,.version-entry strong{font-size:1.1em}
.metric strong:last-child{text-align:right;font-size:1em}
.metric span span{display:block}
.metric>span:first-child span{color:var(--muted);margin-top:22px;font-size:.9em}
.track{height:clamp(12px,.7vw,18px);background:var(--soft);border-radius:99px;overflow:hidden}
.track span{height:100%;background:var(--brand);border-radius:inherit}
.measures>div:first-child .track span{background:var(--success)}
.inputs{display:flex;align-items:end;gap:16px;flex-wrap:wrap;padding:18px 0}
.inputs label{min-width:0;max-width:100%}
.inputs input{display:block;width:100%;margin-top:8px}
.inputs p{width:100%}
.versions .bench-tabs{gap:clamp(16px,4vw,100px);margin-top:clamp(30px,2vw,52px);flex-wrap:wrap}
.versions .bench-tabs [aria-pressed=true]{color:var(--brand);box-shadow:inset 0 -3px var(--brand)}
.version-entry{padding:clamp(18px,1vw,26px);min-height:clamp(124px,6.64vw,170px);border-bottom:1px solid var(--border)}
.version-entry:first-of-type{background:light-dark(#f6f8fb,var(--bg));border-radius:12px}
.version-entry>div{display:flex;gap:12px;flex-wrap:wrap;justify-content:space-between}
.version-entry p{margin:18px 0;color:var(--muted)}
@media(max-width:900px){.metric{grid-template-columns:minmax(0,1fr) auto}.track{grid-area:2/1/3/-1}.metric>span:first-child span{margin-top:10px}}

@media(max-width:540px){.seq{display:none}li small{padding:6px 10px}}
.journal-title{display:flex;align-items:start;justify-content:space-between;gap:18px}
.journal-title h2,.workbench .journal-side h2{font-size:clamp(19px,.99vw,25px);margin:0 0 18px;padding:0;border:0}
.journal>p:not(.journal-tip),.entry p{font-size:.88em;color:var(--muted);margin:0 0 clamp(18px,1.5vw,38px)}
.journal small{font-size:.83em;border-radius:8px;background:var(--bg);color:var(--muted);padding:8px clamp(12px,1.36vw,35px);white-space:nowrap}
.journal-title small{background:light-dark(#fff3e7,var(--warning-bg));color:var(--warning)}
.table-head,.trace-table button,.trace button{display:grid;align-items:center;text-align:left;width:100%;grid-template-columns:1fr 1.6fr .5fr auto;gap:14px;font-size:.93em}
.table-head{background:light-dark(#f5f6f8,var(--bg));padding:18px 26px;color:var(--muted);font-size:.83em;grid-template-columns:1fr 1.6fr .5fr .66fr}
.trace-table button,.trace button{border:0;border-bottom:1px solid var(--border);padding:18px 24px;min-height:clamp(80px,4.55vw,116px);overflow-wrap:anywhere}
.trace button{position:relative;grid-template-columns:1fr 3.8fr auto;border:none;padding-left:7%;min-height:clamp(95px,5.12vw,131px)}
.trace button:before{content:"";position:absolute;left:3%;top:45%;width:14px;height:14px;border:3px solid var(--muted);border-radius:100%}
.trace{border-top:1px solid var(--border);padding-top:14px}
.trace time{grid-area:1/1/3/2}
.trace button span{grid-area:2/2;color:var(--muted);font-size:.9em}
.trace button small{grid-area:1/3/3/4}
.journal-tip{background:var(--accent-bg);padding:clamp(16px,1.04vw,27px);font-size:.9em;color:var(--brand);margin:clamp(16px,1.6vw,41px) 0;min-height:clamp(76px,5.3vw,136px);border-radius:12px}
.journal-tip.amber{background:light-dark(#fff3e7,var(--warning-bg));color:var(--warning)}
.journal-side dl{display:grid;grid-template-columns:30% minmax(0,1fr);align-items:center}
.journal-side dd,.journal-side dt{min-height:0;margin:0;font-size:.92em;padding-block:28px;border-bottom:1px solid var(--border)}
.journal-side .rail-note{background:transparent;padding-inline:0;font-size:.85em}
.entry{background:var(--bg);padding:22px}
@media(max-width:720px){.table-head{display:none}.trace-table button,.trace button{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px;padding:16px 0}.trace button:before,time{display:none}}
</style>
