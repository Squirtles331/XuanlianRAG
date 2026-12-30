<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'

interface Chapter { id: number; title: string; body: string; source?: string }
interface Version { number: number; chapters: Chapter[] }
interface Material { chapters: Chapter[]; history: Version[] }
interface Note {
  id: number
  chapter: number
  paragraph: number
  quote: string
  kind: string
  title: string
  comment: string
  owner: string
  deadline: string
}
interface Review { id: number; original: string; evidence: string; outcome: string }

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const workspace = useWorkspace()
const recheck = computed(() => props.page.slug === 'resubmit')
const initial = computed(() => drafts.entries['/workspace/templates/independent']?.values)
const revision = computed(() => drafts.entries['/workspace/templates/revise']?.values)
const documentTitle = computed(() => drafts.entries['/workspace/writing/create']?.values['标题'] || '未命名材料')
const material = computed<Material>(() => {
  try {
    const content = JSON.parse(drafts.material || '{}') as Material
    const valid = (list: Chapter[]) => Array.isArray(list) && list.every(c =>
      Number.isSafeInteger(c.id) && typeof c.title === 'string' && typeof c.body === 'string')
    if (valid(content.chapters) && Array.isArray(content.history) && content.history.every(v => valid(v.chapters))) return content
  } catch {
    // 保留无法识别的正文，禁止批注反向覆盖材料。
  }
  return { chapters: [], history: [] }
})
const chapters = computed(() => material.value.chapters)
const snapshots = computed(() => [...material.value.history].reverse())
const chapterIndex = ref(0)
const paragraph = ref(0)
const selected = ref(0)
const selectedSnapshot = ref(0)
const notes = ref<Note[]>([])
const reviews = ref<Review[]>([])
const comment = ref('')
const version = ref('')
const notice = ref('')
const original = ref('')
const malformed = ref(false)
const chapter = computed(() => chapters.value[chapterIndex.value])
const paragraphs = computed(() => chapter.value?.body.split(/\r?\n/).filter(line => line.trim()) ?? [])
const note = computed(() => notes.value[selected.value])
const item = computed(() => reviews.value[selected.value])
const blocking = computed(() => notes.value.filter(n => n.kind === '阻断项').length)
const point = (i: number) => String(i + 1).padStart(2, '0')
const name = (c?: Chapter) => c ? c.title.trim() || '未命名章节' : '暂无章节'
const currentText = computed(() => chapters.value.find(c => c.id === note.value?.chapter))
const priorText = computed(() => snapshots.value.find(v => v.number === selectedSnapshot.value)?.chapters.find(c => c.id === note.value?.chapter))
const key = (n: Note) => JSON.stringify([n, chapters.value.find(c => c.id === n.chapter), revision.value])
function values(): Values {
  return recheck.value
    ? { 修订版本: version.value, 复审意见: comment.value, 复核记录: JSON.stringify(reviews.value) }
    : { 核对范围: [...new Set(notes.value.map(n => name(chapters.value.find(c => c.id === n.chapter))))].join('、'),
        复核说明: notes.value.map(n => [n.title, n.comment].filter(Boolean).join(' · ')).filter(Boolean).join('\n'),
        问题批注: JSON.stringify(notes.value) }
}
function load() {
  const saved = drafts.entries[props.page.path]?.values
  malformed.value = false
  comment.value = saved?.['复审意见'] || ''
  version.value = saved?.['修订版本'] || ''
  selected.value = paragraph.value = chapterIndex.value = 0
  selectedSnapshot.value = snapshots.value[0]?.number ?? 0
  notes.value = []
  reviews.value = []
  notice.value = ''
  try {
    const list = JSON.parse(initial.value?.['问题批注'] || '[]') as Note[]
    const stored = JSON.parse(saved?.['复核记录'] || '[]') as Review[]
    if (!Array.isArray(list) || !Array.isArray(stored) || list.some(n => !Number.isSafeInteger(n.id) ||
      typeof n.quote !== 'string' || typeof n.comment !== 'string' || typeof n.title !== 'string')) throw new Error()
    notes.value = list
    if (!list.length && initial.value?.['复核说明']) {
      notes.value.push({ ...blank(), comment: initial.value['复核说明'], title: initial.value['核对范围'] || '' })
    }
    // 正文、批注或整改依据有变化时，旧复核结论失去对应关系，必须重新核对。
    reviews.value = notes.value.map(n => stored.find(r => r.id === n.id && r.original === key(n)) ??
      { id: n.id, original: key(n), outcome: '待核对', evidence: '' })
    if (recheck.value && stored.some(r => !reviews.value.some(r2 => r2.original === r.original))) {
      notice.value = '批注或整改依据有变化，请重新核对本轮意见。'
      comment.value = ''
    }
    if (notes.value.length) locate(false)
  } catch {
    malformed.value = true
  }
  original.value = JSON.stringify(values())
}
function blank(): Note {
  return { id: Date.now(), chapter: chapter.value?.id || 0, paragraph: paragraph.value,
    quote: paragraphs.value[paragraph.value] || '', kind: '一般项', title: '', comment: '', owner: '', deadline: '' }
}
function add() {
  notes.value.push(blank())
  selected.value = notes.value.length - 1
  notice.value = ''
  void nextTick(() => document.getElementById('issue-title')?.focus())
}
function locate(scroll = true) {
  if (!note.value) return
  const index = chapters.value.findIndex(c => c.id === note.value.chapter)
  if (index === -1) {
    if (scroll) notice.value = '原章节不可用，请选择章节和段落后重新关联。'
    return
  }
  chapterIndex.value = index
  const saved = note.value.paragraph
  const at = paragraphs.value[saved] === note.value.quote ? saved : paragraphs.value.indexOf(note.value.quote)
  paragraph.value = Math.max(0, at)
  if (scroll) {
    notice.value = at < 0 && note.value.quote ? '原文已变化，请核对后重新关联。' : ''
    void nextTick(() => document.getElementById('review-line-' + paragraph.value)?.focus())
  }
}
function link() {
  if (!note.value || !chapter.value) return
  note.value.chapter = chapter.value.id
  note.value.paragraph = paragraph.value
  note.value.quote = paragraphs.value[paragraph.value] || ''
  notice.value = '已在草稿中关联当前段落。'
}
function remove() {
  if (!window.confirm('从草稿中移除此条问题批注？')) return
  notes.value.splice(selected.value, 1)
  selected.value = 0
  locate(false)
  notice.value = ''
}
function save() {
  if (workspace.accessBlocked || !workspace.authenticated || malformed.value) return
  if (!recheck.value && !notes.value.length && !initial.value) {
    add()
    notice.value = '请先填写一条审核意见。'
    return
  }
  if (!recheck.value && notes.value.some(n => !n.title.trim() && !n.comment.trim())) {
    notice.value = '请为每条批注填写问题标题或说明。'
    return
  }
  if (recheck.value && !comment.value.trim() && !version.value.trim() && !reviews.value.some(r => r.evidence.trim())) {
    notice.value = '请填写修订版本、复核依据或复审意见。'
    return
  }
  drafts.save(props.page.path, { ...values() })
  original.value = JSON.stringify(values())
  notice.value = '草稿已保留在本次登录中。未提交审核、通知责任人或签核。'
}
function leave() {
  return workspace.accessBlocked || !workspace.authenticated || original.value === JSON.stringify(values()) ||
    window.confirm('有未保存的审核意见，离开会丢失本次修改。继续离开？')
}
watch(() => props.page.path, load, { immediate: true })
onBeforeRouteLeave(leave)
onBeforeRouteUpdate((to, from) => to.path === from.path || leave())
</script>

<template>
  <form class="operation" @submit.prevent="save" @input="notice = ''">
    <p v-if="malformed" role="alert">无法读取本次批注草稿。已保留原内容，请核对来源。</p>
    <div v-else-if="!recheck" class="desk">
      <aside class="outline">
        <header><h2>文档大纲</h2><RouterLink aria-label="编辑提纲" to="/workspace/writing/outline">＋</RouterLink></header>
        <button v-for="(c,i) in chapters" :key="c.id" type="button" :aria-current="i === chapterIndex"
          @click="chapterIndex = i; paragraph = 0">{{ point(i) }}　{{ name(c) }}</button>
        <RouterLink v-if="!chapter" to="/workspace/writing/editor">编写材料</RouterLink>
        <footer>本章引用　{{ chapter?.source ? 1 : 0 }}<p>{{ chapter?.source || '暂无引用线索' }}</p></footer>
      </aside>
      <article>
        <small>本次会话草稿　 /　 {{ documentTitle }}</small>
        <h2>{{ chapter ? point(chapterIndex) + '　' + name(chapter) : '暂无材料正文' }}</h2>
        <p v-if="!paragraphs.length">在材料编写中填写章节正文后，可选择需要核查的段落并添加问题。</p>
        <button v-for="(line,i) in paragraphs" :id="'review-line-'+i" :key="i" class="line" type="button" :aria-pressed="i === paragraph" @click="paragraph = i">
          <span>{{ line }}</span>
          <template v-for="(n,k) in notes" :key="n.id">
            <b v-if="n.chapter === chapter.id && n.paragraph === i && n.quote === line" class="badge warning">{{ point(k) }}</b>
          </template>
        </button>
        <section>
          <h3>参考资料</h3>
          <p>{{ chapter?.source || '当前章节没有填写引用线索。' }}</p>
          <RouterLink to="/workspace/templates/submit">查看送审草稿　›</RouterLink>
        </section>
      </article>
      <aside class="rail">
        <header><h2>审核意见　{{ notes.length }}</h2><button type="button" @click="add">＋ 添加问题</button></header>
        <div class="issue">
          <template v-if="note">
            <select v-model="note.kind" aria-label="问题级别" :class="note.kind === '阻断项' ? 'blocker' : 'info'">
              <option>阻断项</option><option>一般项</option><option>建议</option>
            </select>
            <label class="issue-title">{{ point(selected) }}
              <input id="issue-title" aria-label="问题标题" placeholder="输入问题标题" v-model="note.title" maxlength="120">
            </label>
            <textarea v-model="note.comment" aria-label="复核说明" placeholder="说明问题与需要补充的依据"></textarea>
            <label>责任人<input v-model="note.owner" placeholder="输入拟请协助的责任人"></label>
            <label>整改期限<input v-model="note.deadline" type="datetime-local"></label>
            <footer>
              <button type="button" @click="locate()">定位原文</button>
              <button type="button" :disabled="!chapter" @click="link">关联选中段落</button>
              <button type="button" class="text-button" @click="remove">移除</button>
            </footer>
          </template>
          <template v-else>
            <strong>添加第一条批注</strong>
            <p>选中正文段落后添加问题。也可先记录需要核对的事项，再关联原文。</p>
            <button type="button" @click="add">填写审核意见</button>
          </template>
          <button type="submit" class="primary">保存草稿</button>
        </div>
        <button v-for="(n,i) in notes" :key="n.id" type="button" class="note-row" :aria-pressed="selected === i"
          @click="selected = i; locate(false)">{{ point(i) }}　{{ n.title || '未命名问题' }}　·　{{ n.kind }}　›</button>
        <div class="notice warning">
          <strong>阻断问题　{{ blocking }} 项</strong>
          <p>仅记录本次会话草稿，不会向责任人发送消息。正式审核需核实送审版本与审核资格。</p>
        </div>
        <p v-if="notice" role="status">{{ notice }}</p>
        <RouterLink to="/workspace/templates/resubmit">核对整改与复审意见　›</RouterLink>
      </aside>
    </div>
    <div v-else class="recheck">
      <section>
        <header>
          <div><h2>本轮整改核对</h2><small>原审核意见　{{ notes.length }} 条　 ·　 {{ documentTitle }}</small></div>
          <span class="badge info">复审草稿</span>
        </header>
        <div class="lineup"><span>核对项目</span><span>本轮依据</span><span>级别</span><span>复核意见</span></div>
        <button v-for="(n,i) in notes" :key="n.id" type="button" class="lineup" :aria-pressed="selected === i" @click="selected = i">
          <span>{{ n.title || n.comment }}</span><span>{{ reviews[i].evidence || '待补充' }}</span>
          <span>{{ n.kind }}</span><span class="badge" :class="reviews[i].outcome === '待核对' ? 'warning' : 'info'">{{ reviews[i].outcome }}</span>
        </button>
        <p v-if="!note">尚无独立审核批注。请先在 <RouterLink to="/workspace/templates/independent">独立审核</RouterLink> 中填写并保存问题。</p>
        <template v-else>
          <h3>{{ note.title || '问题说明' }}</h3><p>{{ note.comment }}</p>
          <label>查看对照版本<select v-model="selectedSnapshot">
            <option :value="0">批注所选原文</option>
            <option v-for="v in snapshots" :key="v.number" :value="v.number">快照 {{ v.number }}</option>
          </select></label>
          <div class="comparison">
            <div><strong>{{ selectedSnapshot ? '快照 ' + selectedSnapshot : '批注原文' }}</strong>
              <p>{{ selectedSnapshot ? (priorText?.body || '此版本无对应正文') : (note.quote || '未关联原文') }}</p></div>
            <div><strong>当前草稿　·　{{ name(currentText) }}</strong><p>{{ currentText?.body || '没有对应正文' }}</p></div>
          </div>
          <label>本轮依据<textarea v-model="item.evidence" placeholder="填写本项复核的修订位置、版本或附件依据"></textarea></label>
          <label>复核意见<select v-model="item.outcome"><option>待核对</option><option>建议补充</option><option>建议关闭</option></select></label>
        </template>
        <div v-if="revision" class="revision">
          <h3>整改说明</h3><p>{{ revision['整改说明'] || '未填写' }}</p><p>附件　{{ revision['附件'] || '未填写' }}</p>
        </div>
        <div class="notice info"><strong>复核意见仅针对当前内容</strong><p>正文、附件或问题发生变化后，请重新核实依据。建议关闭不会解除正式阻断。</p></div>
        <footer>
          <RouterLink to="/workspace/templates/independent">定位审核问题　›</RouterLink>
          <RouterLink class="button" to="/workspace/templates/revise">查看整改说明</RouterLink>
        </footer>
      </section>
      <aside>
        <h2>最终签核</h2>
        <div class="notice info"><strong>待核实独立签核资格</strong>
          <p>项目审核服务尚未接入。可先核对修订依据和本次复审意见。</p></div>
        <dl>
          <dt>签核人</dt><dd>待验证</dd>
          <dt>修订版本</dt><dd><input v-model="version" aria-label="修订版本" placeholder="填写需核对的版本"></dd>
          <dt>锁定摘要</dt><dd>未取得送审摘要</dd>
          <dt>阻断批注</dt><dd>{{ blocking }} 项</dd>
          <dt>复审意见</dt><dd><textarea v-model="comment" aria-label="复审意见" placeholder="填写复审意见"></textarea></dd>
        </dl>
        <p>本次登录中的草稿将在刷新或退出时清空。签核须由真实授权的独立审核人完成。</p>
        <p v-if="notice" role="status">{{ notice }}</p>
        <footer>
          <button type="button" disabled>确认签核</button>
          <button type="submit" class="primary">保存草稿</button>
        </footer>
      </aside>
    </div>
  </form>
</template>

<style scoped>
.operation {container-type:inline-size;--rule:light-dark(#e6e6e6,var(--border));min-width:0}
.desk,.recheck {--pad:clamp(18px,2.1cqw,48px);--small:clamp(14px,.75cqw,17px);display:grid;min-height:calc(100dvh - var(--bar-height) - var(--head-height));background:var(--bg);font-size:clamp(16px,.87cqw,20px)}
.desk {grid-template-columns:minmax(0,381fr) minmax(0,1265fr) minmax(0,634fr)}
.operation :is(article,section,aside,button,a,input,header>*,footer>*,dd) {min-width:0;max-width:100%}
.operation :is(header,footer) {display:flex;align-items:center;flex-wrap:wrap;gap:14px;justify-content:space-between}
.operation h2 {font-size:clamp(19px,1.05cqw,24px);margin:0}
.operation :is(small,label,button,.button,dt,.notice,footer,p[role]) {font-size:var(--small)}
.operation :is(label,small,dt) {color:var(--muted)}
.operation :is(input,select,textarea) {width:100%;display:block;min-height:clamp(42px,2.55cqw,58px)}
.operation p {margin:18px 0;line-height:1.65;white-space:pre-wrap}
.operation aside {padding:var(--pad) clamp(18px,1.72cqw,39px)}
.operation .outline {display:flex;flex-direction:column;padding-inline:clamp(12px,.88cqw,20px)}
.outline header {padding-inline:14px;margin-bottom:32px}
.outline header h2 {font-size:clamp(18px,.92cqw,21px)}
.outline button,.note-row {padding:14px;width:100%;text-align:left;justify-content:start;background:transparent;border:0;margin-bottom:16px}
.outline button[aria-current=true],.note-row[aria-pressed=true] {background:var(--surface);color:var(--brand)}
.outline > a {margin:14px}
.outline footer {display:block;margin-top:auto;padding:24px 14px;min-height:clamp(120px,11cqw,251px);color:var(--muted)}
.outline p {color:var(--brand)}
article {padding:clamp(30px,3.94cqw,90px) clamp(20px,6.05cqw,138px);background:var(--surface)}
.desk article h2 {font-size:clamp(23px,1.49cqw,34px);margin:clamp(28px,2.2cqw,50px) 0 clamp(32px,2.85cqw,65px)}
.operation .line {width:100%;background:transparent;border:0;text-align:left;padding:8px 0;justify-content:space-between;margin-bottom:22px;font-size:clamp(17px,.92cqw,21px);font-weight:400}
.line[aria-pressed=true] span {background:light-dark(#fff0e3,var(--warning-bg));padding:6px}
article section {margin-top:clamp(90px,15.5cqw,354px);padding-top:var(--pad);border-top:1px solid var(--rule)}
article section p {padding:16px 20px;background:var(--bg);border-radius:10px;font-size:var(--small)}
.issue {margin:clamp(26px,2.54cqw,58px) 0 clamp(22px,2cqw,46px);padding:clamp(16px,1.2cqw,27px);border:1px solid var(--rule);background:var(--surface);border-radius:15px;min-height:clamp(422px,27.68cqw,631px);display:flex;flex-direction:column;gap:20px}
.issue select {width:auto;align-self:flex-start;font-size:var(--small);min-height:40px;border:none}
.issue input,.issue textarea {margin-top:12px}
.issue .issue-title {display:flex;align-items:center;gap:12px;font-size:clamp(17px,.96cqw,22px)}
.issue-title input {margin:0;border-color:transparent;font-weight:600}
.issue textarea {margin:0;border-color:transparent}
.issue :is(input,textarea):hover {border-color:var(--border)}
.issue .primary {margin-top:auto}
.blocker {color:var(--error);background:var(--error-bg)}
.notice {padding:clamp(16px,1cqw,24px);margin:var(--pad) 0;min-height:clamp(90px,5.18cqw,118px);border-radius:12px}
.notice p {margin:10px 0 0}
.recheck {grid-template-columns:minmax(0,1310fr) minmax(0,846fr);gap:clamp(14px,1.23cqw,28px);padding:var(--pad)}
.recheck>section,.recheck>aside {padding:var(--pad);border:1px solid var(--rule);background:var(--surface);border-radius:18px;display:flex;flex-direction:column}
.recheck header {border-bottom:1px solid var(--rule);padding-bottom:30px;margin-bottom:40px}
.recheck small {display:block;margin-top:22px}
.recheck .badge {min-width:min(7.4cqw,166px);justify-content:center;padding:8px 12px;white-space:normal}
.recheck .lineup {display:grid;grid-template-columns:minmax(0,3fr) minmax(0,3.6fr) minmax(0,1.4fr) minmax(0,1.9fr);gap:12px;align-items:center;text-align:left;font-size:var(--small);background:var(--bg);padding:18px clamp(10px,1.05cqw,24px);color:var(--muted)}
.recheck button.lineup {background:transparent;border:none;border-bottom:1px solid var(--rule);border-radius:0;color:var(--text);min-height:clamp(80px,4.82cqw,110px)}
.recheck button.lineup[aria-pressed=true] {background:var(--accent-bg)}
.recheck :is(h3,label) {margin-top:22px}
.recheck label :is(textarea,select) {margin-top:10px}
.comparison {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;margin-top:22px}
.comparison div {background:var(--bg);border-radius:12px;padding:18px}
.comparison div+div {background:var(--accent-bg)}
.recheck dl {display:grid;grid-template-columns:minmax(0,28fr) minmax(0,72fr);margin:0 0 var(--pad)}
.recheck :is(dt,dd) {margin:0;display:flex;align-items:center;padding:12px 0;min-height:clamp(68px,4.12cqw,94px);border-bottom:1px solid var(--rule)}
.recheck dd {font-size:clamp(16px,.79cqw,18px)}
.recheck aside .notice {min-height:clamp(100px,6.65cqw,152px);margin-bottom:18px}
.recheck aside>p {font-size:var(--small);color:var(--muted)}
.recheck footer {margin-top:auto;padding:var(--pad) 0 18px}
.recheck aside footer {justify-content:end;border-top:1px solid var(--rule)}
.recheck footer :is(button,.button) {min-width:clamp(120px,9.8cqw,224px)}
@container (max-width:1360px) {
  .desk {grid-template-columns:minmax(170px,24%) minmax(0,1fr)}
  .desk .rail {grid-column:1/-1}
  article section {margin-top:72px}
}
@container (max-width:1060px) {
  .recheck {grid-template-columns:minmax(0,1fr)}
}
@container (max-width:720px) {
  .desk,.comparison {grid-template-columns:minmax(0,1fr)}
  .outline footer {padding:12px;min-height:0}
  .recheck {padding:12px}
  .recheck div.lineup {display:none}
  .recheck button.lineup {grid-template-columns:repeat(2,minmax(0,1fr))}
}
</style>
