<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { coverage, estimate } from './calculations'

interface Chapter { id: number; title: string; body: string; locked?: boolean; instruction?: string }
interface Note { id: number; title: string; chapter: number; quote: string; comment: string }
interface Part {
  heading: string
  text: string
  hint: string
  state: string
  link?: string
  edit?: string
}
const props = defineProps<{ page: ProductPage; values?: Values }>()
const emit = defineEmits<{ update: [patch: Values] }>()
const drafts = useDrafts()
const choice = ref(0)
const editing = ref('')
watch(() => props.page.path, () => { choice.value = 0; editing.value = '' })
const slug = computed(() => props.page.slug)
const data = (key: string): Values => drafts.entries['/workspace/' + key]?.values ?? {}
const values = computed(() => props.values ?? data(props.page.group + '/' + slug.value))
const chapters = computed<Chapter[]>(() => {
  try {
    const list = JSON.parse(drafts.material || '{}').chapters as Chapter[]
    if (Array.isArray(list) && list.every(c => Number.isInteger(c.id) && typeof c.title === 'string' && typeof c.body === 'string')) return list
  } catch {
    // 材料只读。草稿格式不兼容时不回写、不推测章节。
  }
  return []
})
const notes = computed<Note[]>(() => {
  try {
    const list = JSON.parse(data('templates/independent')['问题批注'] || '[]') as Note[]
    if (Array.isArray(list) && list.every(n => Number.isInteger(n.id) && typeof n.title === 'string' && typeof n.quote === 'string')) return list
  } catch {
    // 老草稿只保留复核说明，仍可用于核对。
  }
  return []
})
const note = computed(() => notes.value[choice.value])
const chapter = computed(() => note.value && slug.value === 'revise'
  ? chapters.value.find(c => c.id === note.value.chapter) : chapters.value[choice.value])
const heading = computed(() => {
  const v = values.value
  switch (slug.value) {
    case 'review': return data('planning/roadmap')['阶段名称'] || '建设路线'
    case 'document': return (v['对象'] || '文档') + ' · 分析摘要'
    case 'failures': return chapter.value?.title || data('writing/section')['选中章节'] || '章节内容核对'
    case 'summary': return data('collaboration/orchestration')['协同目标'] || '协同建议'
    case 'revise': return note.value?.title || '整改修订'
    default: return v['名称'] || '公式版本'
  }
})
const subtitle = computed(() => {
  const v = values.value
  switch (slug.value) {
    case 'review': return (v['计划版本'] || '规划草案') + '　 /　 顾问复核'
    case 'document': return '资料分析　 /　 ' + (v['结果用途'] || '待核查候选')
    case 'failures': return '会话草稿　 /　 未取得生成服务记录'
    case 'summary': return '联合分析　 /　 本次登录的草稿汇总'
    case 'revise': return '审核意见草稿　 /　 ' + (chapter.value?.title || '待关联章节')
    default: return '资产登记　 /　 ' + (data('capabilities/register')['版本'] || '暂无原版本')
  }
})
function join(...parts: (string | undefined)[]) {
  return parts.filter(p => p?.trim()).join('　·　')
}
function describe(fields: Values, ...keys: string[]) {
  return keys.filter(k => fields[k]?.trim()).map(k => k + ' ' + fields[k]).join('，')
}
function costs(): Part {
  const budget = data('planning/budget')
  const amount = estimate(budget)
  return { heading: slug.value === 'summary' ? '费用测算' : '预算假设', state: amount.value ? '仅估算' : '待补充',
    text: join(describe(budget, '数量', '假设单价'), amount.value && '估算合计 ' + amount.value, budget['预算依据']),
    hint: '请先填写预算数量、假设单价和依据。', link: 'planning/budget' }
}
const rows = computed<Part[]>(() => {
  const v = values.value
  if (slug.value === 'review') {
    const scope = data('planning/gaps')
    const roadmap = data('planning/roadmap')
    return [
      { heading: '现状与范围', text: describe(scope, '当前情况', '目标', '差距'), hint: '请先在目标差距中记录现状和目标。', state: '待核对', link: 'planning/gaps' },
      { heading: '建设任务', text: join(roadmap['建设任务'], describe(roadmap, '责任人', '开始日期', '截止日期', '前置条件'),
        describe(data('planning/risks'), '风险', '处理')), hint: '请在分期路线中补充建设任务。', state: '待复核', link: 'planning/roadmap' },
      costs(),
    ]
  }
  if (slug.value === 'document') {
    const facts = data('analysis/facts')
    const candidate = data('analysis/candidates')
    return [
      { heading: '分析记录', text: join(describe(v, '对象', '指标', '单位'), describe(candidate, '事实名称', '数值及单位', '时间范围')),
        hint: '选择对象、指标与单位，核对候选记录。', state: '待核查', link: 'analysis/candidates' },
      { heading: '来源位置', text: v['来源位置'] || join(describe(facts, '来源一', '来源二'), candidate['采用依据']),
        hint: '补充资料名称、页码、表格或段落位置。', state: '来源线索', edit: '来源位置' },
      { heading: '缺失资料', text: v['缺失资料'] || describe(data('analysis/missing'), '缺少字段', '统计周期', '责任人'),
        hint: '记录尚未取得的资料与统计周期。', state: '待补充', edit: '缺失资料' },
    ]
  }
  if (slug.value === 'failures') {
    const c = chapter.value
    return [
      { heading: '保留原文', text: c?.body || '', hint: '本次会话没有可核对的章节正文。', state: '草稿', link: 'writing/editor' },
      { heading: '锁定段落', text: c?.locked ? '当前章节已由用户锁定，暂停直接编辑。' : c ? '当前章节未锁定。' : '',
        hint: '先在提纲中选择要保留的章节。', state: c?.locked ? '人工锁定' : '提纲设置', link: 'writing/outline' },
      { heading: '续写要求', text: c?.instruction || data('writing/section')['写作要求'] || '',
        hint: '没有可核对的续写要求。未自动生成或替换正文。', state: '待核对', link: 'writing/section' },
    ]
  }
  if (slug.value === 'summary') {
    const scope = data('collaboration/decision')
    const devices = data('diagnostics/devices')
    const result = coverage(devices)
    return [
      { heading: '设备范围', text: describe(scope, '设备总量', '排除项', '采用范围', '裁定说明'),
        hint: '暂无本次登录的人工裁定草稿。', state: '裁定草稿', link: 'collaboration/decision' },
      { heading: '接入情况', text: join(describe(devices, '在役设备总数', '已接入设备数'), result.value && '按输入复算 ' + result.value,
        describe(data('collaboration/evidence'), '证据名称', '来源', '核查说明')), hint: '请先核对设备联网诊断和黑板证据。', state: '待核查', link: 'collaboration/evidence' },
      costs(),
    ]
  }
  if (slug.value === 'revise') {
    return [
      { heading: '原稿与意见', text: note.value ? join(note.value.quote, note.value.comment) : data('templates/independent')['复核说明'],
        hint: '暂无与本次整改关联的原文或意见。', state: '批注草稿', link: 'templates/independent' },
      { heading: '修订稿', text: join(chapter.value?.body, v['整改说明']), hint: '请核对材料正文并补充整改说明。', state: '拟修订', link: 'writing/editor' },
      { heading: '新增附件', text: v['附件'], hint: '填写附件名称与版本，此处仅记录引用线索。', state: '待复审', edit: '附件' },
    ]
  }
  const asset = data('capabilities/register')
  return [
    { heading: '定义', text: join(describe(v, '适用范围', '来源'), describe(asset, '缺失处理')), hint: '补充适用范围与依据。', state: '候选', link: 'capabilities/register' },
    { heading: '公式', text: v['计算口径'], hint: '写明计算方法、分母及缺失值处理。', state: '候选', edit: '计算口径' },
    { heading: '版本比较', text: join(describe(asset, '计算口径'), describe(v, '变更点')), hint: '填入原版本计算口径或本次变更说明。',
      state: asset['计算口径'] && v['计算口径'] === asset['计算口径'] ? '口径相同' : '待核对' },
  ]
})
function update(field: string, event: Event) {
  emit('update', { [field]: (event.target as HTMLInputElement).value })
}
</script>

<template>
  <article class="paper-evidence" :class="{ operation: slug === 'review' }">
    <header>
      <span>{{ subtitle }}</span>
      <select v-if="slug === 'failures' && chapters.length > 1" v-model="choice" aria-label="核对章节">
        <option v-for="(c,i) in chapters" :key="c.id" :value="i">{{ i + 1 }}　{{ c.title || '未命名章节' }}</option>
      </select>
      <select v-if="slug === 'revise' && notes.length > 1" v-model="choice" aria-label="核对问题">
        <option v-for="(n,i) in notes" :key="n.id" :value="i">{{ i + 1 }}　{{ n.title || '未命名问题' }}</option>
      </select>
    </header>
    <h2 v-if="slug === 'formula'" class="formula-title">
      <input :value="values['名称']" aria-label="名称" maxlength="240" placeholder="输入公式名称" @input="update('名称', $event)">
      <span>· 公式版本</span>
    </h2>
    <h2 v-else>{{ heading }}</h2>
    <section v-for="(row,i) in rows" :key="row.heading">
      <div class="row">
        <h3><span v-if="!['failures','revise'].includes(slug)">0{{ i + 1 }}　</span>{{ row.heading }}</h3>
        <span class="badge" :class="row.text && !row.state.startsWith('待') ? 'info' : 'warning'">
          {{ row.text ? row.state : '待补充' }}
        </span>
      </div>
      <textarea v-if="row.edit && (editing === row.edit || row.edit === '计算口径')" :value="values[row.edit]"
        :aria-label="row.edit === '计算口径' ? row.edit : '编辑' + row.edit" :placeholder="row.hint" rows="2"
        :maxlength="row.edit === '附件' ? 240 : 2000" @input="update(row.edit, $event)" />
      <p v-else>{{ row.text || row.hint }}</p>
      <button v-if="row.edit && row.edit !== '计算口径'" type="button" class="text-button" :aria-expanded="editing === row.edit"
        @click="editing = editing === row.edit ? '' : row.edit">{{ editing === row.edit ? '收起编辑' : '编辑' + row.edit }}</button>
      <RouterLink v-else-if="row.link" :to="'/workspace/' + row.link">查看{{ row.heading }}　›</RouterLink>
    </section>
    <footer>
      <span>{{ page.moduleName }}　 /　 本次会话</span>
      <RouterLink v-if="slug === 'review'" to="/workspace/planning/risks">核对风险调整　›</RouterLink>
      <RouterLink v-else-if="slug === 'failures'" to="/workspace/writing/restore">对照草稿与快照　›</RouterLink>
      <RouterLink v-else-if="slug === 'summary'" to="/workspace/collaboration/delegation">查看委派草稿　›</RouterLink>
      <span v-else>草稿预览</span>
    </footer>
  </article>
</template>

<style scoped>
:global(.workbench .v3-primary:has(> .paper-evidence)) {
  padding:clamp(16px,1.875vw,48px) clamp(16px,3.125vw,80px) clamp(16px,2.07vw,53px);
  background:light-dark(#f6f8fb,var(--bg));
}
.paper-evidence {
  --rule:light-dark(#e6e6e6,var(--border)); --minor:clamp(14px,.67vw,17px);
  min-width:0;display:flex;flex-direction:column;container-type:inline-size;
  min-height:clamp(736px,43.44vw,1112px);padding:clamp(20px,2.07vw,53px) clamp(18px,3.28vw,84px);
  background:var(--surface);border:1px solid var(--rule);border-radius:4px
}
header,footer,.row,.formula-title {display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px}
header,footer {color:var(--muted);font-size:var(--minor)}
header {padding-bottom:clamp(16px,1.25vw,32px);border-bottom:1px solid var(--rule);font-size:clamp(15px,.71vw,18px)}
header select {max-width:100%;min-width:0}
.paper-evidence h2 {font-size:clamp(24px,1.41vw,36px);line-height:1.5;margin:clamp(24px,1.64vw,42px) 0 clamp(32px,2.3vw,59px)}
.paper-evidence h3 {margin:0;color:var(--text);font-size:clamp(18px,.9vw,23px)}
section {min-height:clamp(154px,9.22vw,236px);padding-bottom:22px}
.row .badge {min-width:clamp(82px,7.1vw,182px);justify-content:center;padding:8px 14px;font-size:var(--minor)}
p,textarea {margin:clamp(12px,.7vw,18px) 0 8px;white-space:pre-wrap;color:var(--label);font-size:clamp(16px,.82vw,21px)}
textarea,.formula-title input {display:block;min-width:0;font:inherit;color:inherit;padding:4px 6px;border-color:transparent}
.formula-title input {flex:1 1 220px}
textarea:hover,.formula-title input:hover {border-color:var(--border)}
section :is(a,.text-button) {padding:0;font-size:var(--minor);min-height:28px}
footer {margin-top:auto;border-top:1px solid var(--rule);padding-top:clamp(20px,1.3vw,34px)}
@container(max-width:480px) {
  header select,.formula-title input {width:100%}
  .formula-title span {display:none}
  .row {align-items:flex-start}
  .row .badge {padding:4px 8px}
}
</style>
