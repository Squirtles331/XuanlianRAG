<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Tab, TabGroup, TabList, TabPanel, TabPanels } from '@headlessui/vue'

interface Chapter { id: number; title: string; body: string; instruction?: string; source?: string; locked?: boolean }
interface Snapshot {
  number: number
  chapters: Chapter[]
  merged?: { base: number; records: { title: string; source: string }[] }
}
interface Draft { chapters: Chapter[]; history: Snapshot[]; nextId: number }

const model = defineModel<string>({ required: true })
const props = withDefaults(defineProps<{ mode?: string; title?: string; slug?: string }>(), { mode: 'edit', title: '', slug: '' })
const snapshotLimit = 8
const selected = ref(0)
const version = ref<number>()
const comparing = ref(false)
const preview = ref(false)
const status = ref('')
const merging = ref(false)
const report = computed(() => history.value.find(s => s.merged))
const compare = computed(() => comparing.value || (props.mode === 'compare' && props.slug !== 'merge' && !merging.value))
const readonly = computed(() => props.mode === 'read' || preview.value)
const cursor = ref(0)
const useSaved = ref(new Set<number>())
const output = ref('Markdown（.md）')
const formatted = ref(false)
const range = ref('仅当前章节')
const viewingSaved = ref(false)
const assistant = ref(true)
const body = ref<HTMLTextAreaElement>()
const suggestion = ref('')
const reviewing = ref(false)
const selection = ref([0, 0])
const undoStack = ref<string[]>([])
const redoStack = ref<string[]>([])

function validChapters(value: unknown, nextId: number): value is Chapter[] {
  return Array.isArray(value) && value.length > 0 &&
    value.every(item => item && Number.isSafeInteger(item.id) && item.id > 0 && item.id < nextId &&
      typeof item.title === 'string' && typeof item.body === 'string' &&
      (item.instruction === undefined || typeof item.instruction === 'string') &&
      (item.source === undefined || typeof item.source === 'string') &&
      (item.locked === undefined || typeof item.locked === 'boolean')) &&
    new Set(value.map(item => item.id)).size === value.length
}

// 仅接受本组件的会话草稿。无法识别时保留父级原值，避免编辑覆盖旧内容。
function parseDraft(value: string): Draft | null {
  if (!value) return { chapters: [{ id: 1, title: '', body: '' }], nextId: 2, history: [] }
  try {
    const data = JSON.parse(value) as Draft
    if (Number.isSafeInteger(data.nextId) && validChapters(data.chapters, data.nextId) &&
      Array.isArray(data.history) && data.history.length <= snapshotLimit &&
      data.history.every((item, index) => Number.isSafeInteger(item.number) &&
        item.number > (data.history[index - 1]?.number ?? 0) && validChapters(item.chapters, data.nextId) &&
        (!item.merged || (Number.isSafeInteger(item.merged.base) && Array.isArray(item.merged.records) &&
          item.merged.records.every(row => typeof row.title === 'string' && typeof row.source === 'string'))))) {
      return data
    }
  } catch {
    return null
  }
  return null
}

const draft = ref(parseDraft(model.value))
let lastValue = model.value
function commit(message = '') {
  lastValue = JSON.stringify(draft.value)
  model.value = lastValue
  status.value = message
}

watch(model, value => {
  if (lastValue === value) return
  lastValue = value
  draft.value = parseDraft(value)
  selected.value = 0
  version.value = undefined
  status.value = ''
  resetView()
})
function resetView() {
  comparing.value = preview.value = merging.value = formatted.value = viewingSaved.value = false
  cursor.value = 0
  useSaved.value.clear()
  status.value = ''
  discardTools()
}
watch(() => [props.mode, props.slug], resetView)

const chapters = computed(() => draft.value?.chapters ?? [])
const current = computed(() => chapters.value[selected.value])
const history = computed(() => [...(draft.value?.history ?? [])].reverse())
const baseline = computed(() => history.value.find(item => item.number === version.value) ?? history.value[0])
const count = (text: string) => Array.from(text.replace(/\s/g, '')).length
const total = computed(() => chapters.value.reduce((sum, chapter) => sum + count(chapter.body), 0))
const number = (index: number) => String(index + 1).padStart(2, '0')
const name = (item: Chapter) => item.title.trim() || '未命名章节'
const copy = (items: Chapter[]) => items.map(item => ({ ...item }))
const dirty = computed(() => {
  const saved = history.value[0]?.chapters
  return saved ? JSON.stringify(saved) !== JSON.stringify(chapters.value)
    : chapters.value.length > 1 || chapters.value.some(c => c.title.trim() || c.body.trim() || c.locked || c.instruction || c.source)
})
const visibleChapters = computed(() => viewingSaved.value && baseline.value ? baseline.value.chapters : chapters.value)
const outputText = computed(() => {
  const markdown = output.value.startsWith('Markdown')
  return ['【草稿 · 仅供内部评阅】', (markdown ? '# ' : '') + (props.title || '未命名材料'),
    ...chapters.value.map((c, i) => (markdown ? '## ' : '') + number(i) + ' ' + name(c) + '\n\n' + c.body +
      (c.source ? '\n\n引用线索：' + c.source : ''))].join('\n\n')
})
function discardTools() {
  undoStack.value = []
  redoStack.value = []
  suggestion.value = ''
  selection.value = [0, 0]
  reviewing.value = false
}
watch(current, discardTools)
function editBody(value: string) {
  if (readonly.value || current.value.locked || current.value.body === value) return
  undoStack.value.push(current.value.body)
  if (undoStack.value.length > 30) undoStack.value.shift()
  redoStack.value = []
  current.value.body = value
  selection.value = [0, 0]
  reviewing.value = false
  commit()
}
function undo(back: boolean) {
  if (readonly.value || current.value.locked) return
  const value = (back ? undoStack : redoStack).value.pop()
  if (value === undefined) return
  const destination = back ? redoStack : undoStack
  destination.value.push(current.value.body)
  current.value.body = value
  selection.value = [0, 0]
  reviewing.value = false
  commit()
}
function selectText() {
  if (!body.value) return
  selection.value = [body.value.selectionStart, body.value.selectionEnd]
  reviewing.value = false
}
const excerpt = computed(() => current.value?.body.slice(selection.value[0], selection.value[1]))
function replaceSelection(value: string) {
  if (readonly.value || current.value.locked) return
  const [start, end] = selection.value
  const text = current.value.body
  editBody(text.slice(0, start) + value + text.slice(end))
  suggestion.value = ''
  reviewing.value = false
}

function add() {
  if (!draft.value) return
  draft.value.chapters.push({ id: draft.value.nextId++, title: '', body: '' })
  selected.value = chapters.value.length - 1
  commit()
}
function move(offset: number) {
  const target = selected.value + offset
  if (!chapters.value[target]) return
  const [item] = chapters.value.splice(selected.value, 1)
  chapters.value.splice(target, 0, item)
  selected.value = target
  commit()
}
function removeChapter() {
  if (chapters.value.length < 2 || !window.confirm('删除本章及正文？')) return
  chapters.value.splice(selected.value, 1)
  selected.value = Math.min(selected.value, chapters.value.length - 1)
  commit('已从当前草稿移除章节。')
}

function snapshot(merged?: Snapshot['merged']) {
  if (!draft.value || (!merged && !dirty.value)) return
  const records = draft.value.history
  const number = (records.at(-1)?.number ?? 0) + 1
  records.push({ number, chapters: copy(chapters.value), merged })
  if (records.length > snapshotLimit) records.shift()
  version.value = number
  commit('已在本次会话保留快照 ' + number + '。')
}

// 按稳定的章节标识比较，移动章节或修改标题不会导致正文对应错误。
const differences = computed(() => {
  const before = baseline.value?.chapters ?? []
  const old = new Map(before.map((item, i) => [item.id, { item, i }]))
  const live = new Map(chapters.value.map((item, i) => [item.id, { item, i }]))
  return [...new Set([...live.keys(), ...old.keys()])].flatMap(id => {
    const from = old.get(id)
    const to = live.get(id)
    const changes: string[] = []
    if (!from) changes.push('新增')
    else if (!to) changes.push('删除')
    else {
      if (from.i !== to.i) changes.push('位置变更')
      if (from.item.title !== to.item.title) changes.push('标题修改')
      if (from.item.body !== to.item.body) changes.push('正文修改')
      if (from.item.source !== to.item.source) changes.push('引用修改')
      if (from.item.instruction !== to.item.instruction) changes.push('要求修改')
      if (!!from.item.locked !== !!to.item.locked) changes.push('锁定变更')
    }
    return changes.length ? [{ id, from, to, changes }] : []
  })
})

watch(baseline, () => { cursor.value = 0; useSaved.value.clear() })
const change = computed(() => baseline.value && differences.value[cursor.value])
const sides = computed(() => [change.value?.to, change.value?.from])
function pick(saved: boolean) {
  if (!change.value) return
  if (saved) useSaved.value.add(change.value.id)
  else useSaved.value.delete(change.value.id)
}
// 按章节标识合并，采用快照的章节按原位置插入，其余章节维持当前相对次序。
const combined = computed(() => {
  const items = chapters.value.filter(c => !useSaved.value.has(c.id))
  baseline.value?.chapters.forEach((c, i) => {
    if (useSaved.value.has(c.id)) items.splice(i, 0, c)
  })
  return items
})
function merge() {
  if (!draft.value || !baseline.value || readonly.value || !combined.value.length || !differences.value.length) return
  if (!window.confirm('按所选章节合并为新的会话快照？合并前的草稿也会保留为快照，最多保留最近 8 份。')) return
  const base = baseline.value.number
  const items = copy(combined.value)
  const records = differences.value.map(d => {
    const fromSnapshot = useSaved.value.has(d.id)
    const chosen = fromSnapshot ? d.from : d.to
    return { title: name((d.to ?? d.from)!.item), source: (fromSnapshot ? '快照 ' + base : '本地草稿') +
      (chosen ? ' · ' + d.changes.join('、') : ' · 移除章节') }
  })
  snapshot()
  draft.value.chapters = items
  selected.value = 0
  snapshot({ base, records })
  comparing.value = false
  merging.value = true
}

function restore() {
  const previous = baseline.value
  if (!draft.value || !previous || !differences.value.length || readonly.value) return
  if (!window.confirm('将整份草稿恢复到快照 ' + previous.number + '？当前内容会保留在版本记录中。')) return
  snapshot()
  draft.value.chapters = copy(previous.chapters)
  selected.value = 0
  comparing.value = false
  commit('已恢复快照 ' + previous.number + ' 的内容，可在版本记录中找回恢复前的草稿。')
}
</script>

<template>
  <section class="material-editor" aria-label="材料草稿">
    <p v-if="!draft" role="alert">无法识别当前材料的草稿格式，已保留原始内容。</p>

    <div v-else-if="compare" class="revision canvas">
      <div class="notice warn actions">
        <div>
          <strong>{{ !baseline ? '暂无对照快照' : change ? '逐章核对版本差异' : '草稿与所选快照一致' }}</strong>
          <p>{{ baseline ? '逐章选择保留的内容。合并时保留最近 8 份会话快照。' : '先在正文编辑中保存快照，再修改章节，即可在此比较。' }}</p>
        </div>
        <label v-if="baseline">对照版本
          <select :value="baseline.number" @change="version = Number(($event.target as HTMLSelectElement).value)">
            <option v-for="item in history" :key="item.number" :value="item.number">快照 {{ item.number }}</option>
          </select>
        </label>
        <button v-if="comparing" type="button" @click="comparing = false">{{ readonly ? '返回预览' : '返回编辑' }}</button>
        <RouterLink v-else class="button" to="/workspace/writing/editor">返回编辑</RouterLink>
        <button v-if="!readonly" type="button" :disabled="!change" @click="restore">恢复此快照</button>
        <button v-if="!readonly" type="button" class="primary" :disabled="!change || !combined.length" @click="merge">合并选中内容</button>
      </div>
      <div class="diff">
        <article v-for="(side, i) in sides" :key="i" class="card">
          <header class="actions">
            <div>
              <h2>{{ i ? (baseline ? '快照 ' + baseline.number : '对照快照') : '你的草稿' }}</h2>
              <small>{{ i ? '当前会话版本记录' : '本地编辑' }}　·　{{ (i ? baseline?.chapters.length : chapters.length) || 0 }} 章</small>
            </div>
            <button v-if="change && !readonly" :aria-pressed="useSaved.has(change.id) === !!i" @click="pick(!!i)">
              {{ useSaved.has(change.id) === !!i ? '已选择本章' : '选用此章' }}
            </button>
          </header>
          <template v-if="change">
            <h3>{{ side ? number(side.i) + '　' + name(side.item) : '无此章节' }}</h3>
            <p class="muted">{{ change.changes.join(' · ') }}</p>
            <div class="notice" :class="i ? 'dropped' : 'success'">
              <strong>{{ side ? '章节正文' : '选用后将移除此章' }}</strong>
              <p v-if="side" class="body">{{ side.item.body || '本章暂无正文' }}</p>
            </div>
            <p class="body">{{ side?.item.instruction || '未填写写作要求' }}</p>
            <footer>引用线索　{{ side?.item.source || '暂无' }}　·　{{ side?.item.locked ? '正文已锁定' : '未锁定' }}</footer>
          </template>
          <template v-else>
            <section v-for="(c, index) in (i ? baseline?.chapters : chapters)" :key="c.id">
              <h3>{{ number(index) }}　{{ name(c) }}</h3>
              <p class="body">{{ c.body || '本章暂无正文' }}</p>
            </section>
            <p v-if="i && !baseline" class="muted">本次会话还没有保存快照。</p>
          </template>
        </article>
      </div>
      <footer class="actions">
        <div>
          <strong>{{ change ? '差异 ' + (cursor + 1) + ' / ' + differences.length : '共 0 处差异' }}</strong>
          <p class="muted">{{ combined.length ? '选用快照中的 ' + useSaved.size + ' 处修改，其余保留本地草稿。' : '至少需要保留一章。' }}</p>
        </div>
        <button :disabled="cursor === 0" @click="cursor--">上一个差异</button>
        <button :disabled="cursor + 1 >= differences.length" @click="cursor++">下一个差异</button>
      </footer>
    </div>

    <div v-else-if="merging || slug === 'merge'" class="folio canvas">
      <div class="ledger">
        <div class="result" :class="report ? 'success' : 'info'">
          <span class="badge">{{ report ? '已保留' : '当前会话' }}</span>
          <h2>{{ report ? '已合并为草稿快照 ' + report.number : '暂无合并记录' }}</h2>
          <p>{{ report ? '基于快照 ' + report.merged?.base + ' 和本地草稿合并。' : '保存快照后，可在比较修改中选择各章节要保留的版本。' }}</p>
        </div>
        <h3>处理记录</h3>
        <div v-for="(row, index) in report?.merged?.records" :key="index" class="actions entry">
          <div><strong>{{ row.title }}</strong><p class="muted">{{ row.source }}</p></div>
          <span class="badge success">已处理</span>
        </div>
        <p v-if="!report" class="muted">完成合并后，这里会列出各章节的处理方式。</p>
      </div>
      <aside class="rail">
        <h2>下一步</h2>
        <label>最新快照<strong>{{ history[0] ? '快照 ' + history[0].number : '尚未保存' }}</strong></label>
        <label>合并范围<strong>{{ report ? report.merged?.records.length + ' 个章节' : '暂无' }}</strong></label>
        <label>对照版本<strong>{{ report ? '快照 ' + report.merged?.base : '未选择' }}</strong></label>
        <label>当前草稿<strong>{{ dirty ? '有未保存的更改' : '当前会话' }}</strong></label>
        <div class="notice info">仅保存在本次会话。送审前请先核对完整的正文和引用。</div>
        <footer>
          <button v-if="slug === 'editor'" @click="resetView">回到编辑器</button>
          <RouterLink v-else class="button" to="/workspace/writing/editor">回到编辑器</RouterLink>
          <RouterLink v-if="report" class="primary button" to="/workspace/templates/submit">填写送审草稿</RouterLink>
          <button v-else class="primary" @click="comparing = true">比较修改</button>
        </footer>
      </aside>
    </div>

    <div v-else-if="mode === 'outline' || slug === 'preview'" class="folio canvas">
      <article class="document">
        <small>{{ readonly ? '仅供内部评阅　 /　 未正式发布' : '会话提纲　 /　 选择章节可调整顺序' }}</small>
        <h2>{{ title || '未命名材料' }} · {{ readonly ? '草稿' : '提纲' }}</h2>
        <pre v-if="formatted" class="body">{{ outputText }}</pre>
        <template v-else>
          <section v-for="(c, i) in chapters" :key="c.id" class="line" :class="{ full: readonly }">
            <div class="actions">
              <h3 v-if="readonly">{{ number(i) }}　{{ name(c) }}</h3>
              <button v-else class="chapter" :aria-current="selected === i ? 'true' : undefined" @click="selected = i">
                {{ number(i) }}　{{ name(c) }}
              </button>
              <span class="badge" :class="c.body.trim() ? 'info' : 'warning'">{{ c.body.trim() ? '草稿' : '待编写' }}</span>
            </div>
            <p class="body">{{ readonly ? (c.body || '本章暂无正文') : (c.instruction || '可在章节设置中补充写作要求。') }}</p>
            <small v-if="readonly && c.source">引用线索　{{ c.source }}</small>
          </section>
        </template>
        <footer class="actions muted"><span>共 {{ chapters.length }} 章　 /　 {{ total }} 字</span>当前版本</footer>
      </article>
      <aside v-if="readonly" class="rail">
        <h2>草稿导出</h2>
        <label>导出格式
          <select v-model="output"><option>Markdown（.md）</option><option>纯文本（.txt）</option></select>
        </label>
        <label>备选格式<strong>{{ output.startsWith('Markdown') ? '纯文本（.txt）' : 'Markdown（.md）' }}</strong></label>
        <label>文件标识<strong>草稿 · 仅供内部评阅</strong></label>
        <label>可用范围<strong>本页预览</strong></label>
        <div class="notice success">预览保留草稿标识。下载与正式出件需在成果中心完成授权检查。</div>
        <footer>
          <RouterLink class="button" to="/workspace/writing/editor">返回编辑</RouterLink>
          <button class="primary" @click="formatted = !formatted">{{ formatted ? '返回排版预览' : '预览导出内容' }}</button>
        </footer>
      </aside>
      <aside v-else class="rail">
        <h2>章节设置</h2>
        <label>选中章节<input v-model="current.title" aria-label="章节标题" placeholder="输入章节标题" maxlength="120" @input="commit()"></label>
        <label>写作要求<input v-model="current.instruction" placeholder="填写需要保留的条件与细节" @input="commit()"></label>
        <label>预览范围<select v-model="range"><option>仅当前章节</option><option>全部章节</option></select></label>
        <label>人工锁定
          <strong><input type="checkbox" v-model="current.locked" @change="commit()"> 保留本章正文，暂停直接编辑</strong>
        </label>
        <div class="actions">
          <button :disabled="!selected" @click="move(-1)">上移</button>
          <button :disabled="selected === chapters.length - 1" @click="move(1)">下移</button>
          <button :disabled="chapters.length === 1 || current.locked" @click="removeChapter">删除本章</button>
        </div>
        <div class="notice warning">{{ range === '仅当前章节' ? name(current) + ' · ' + count(current.body) + ' 字' : chapters.length + ' 章 · ' + total + ' 字' }}
          <p>确认时保留本次会话快照，未填写的内容留待人工编写。</p>
        </div>
        <footer>
          <button @click="add">添加章节</button>
          <button class="primary" :disabled="!dirty" @click="snapshot()">确认提纲并保存</button>
        </footer>
      </aside>
    </div>

    <div v-else-if="mode === 'read' || mode === 'recover' || preview" class="paired canvas">
      <article class="card">
        <header class="actions">
          <div>
            <h2>{{ mode === 'recover' ? '核对草稿与快照' : (title || '未命名材料') }}</h2>
            <small>{{ viewingSaved && baseline ? '已保存快照 ' + baseline.number : '本次会话草稿' }}　 /　 仅供阅读</small>
          </div>
          <span v-if="mode === 'recover'" class="badge warning">{{ differences.length && baseline ? '版本有变化' : '会话草稿' }}</span>
        </header>
        <template v-if="mode === 'recover'">
          <div class="review">
            <section v-for="(items,i) in [chapters,baseline?.chapters]" :key="i">
              <strong>{{ !i ? '我的草稿' : baseline ? '对照版本 · 快照 ' + baseline.number : '对照版本' }}</strong>
              <small>{{ items ? items.length + ' 章' : '尚无快照' }}</small>
              <div v-for="(c,k) in items" :key="c.id">
                <small>{{ number(k) }}　{{ name(c) }}</small>
                <p class="body">{{ c.body || '本章暂无正文' }}</p>
              </div>
            </section>
          </div>
          <div class="notice info"><strong>草稿与快照独立保留</strong><p>恢复时会替换整份草稿。如需保留部分修改，可逐章对比并合并。</p></div>
        </template>
        <template v-else>
          <div class="notice warn"><strong>只读预览　·　{{ visibleChapters.length }} 章</strong>
            <p>本页不修改正文。切换版本可核对已保存的内容。</p>
          </div>
          <section v-for="(c,i) in visibleChapters" :key="c.id" class="reading">
            <h3>{{ number(i) }}　{{ name(c) }}</h3>
            <p class="body">{{ c.body || '本章暂无正文' }}</p>
            <small v-if="c.source">引用线索　{{ c.source }}</small>
          </section>
        </template>
        <footer class="actions">
          <button v-if="mode !== 'recover'" :disabled="!baseline" @click="viewingSaved = !viewingSaved">{{ viewingSaved ? '查看当前草稿' : '查看已保存版本' }}</button>
          <button v-else :disabled="!baseline" @click="comparing = true">查看版本记录</button>
          <button v-if="preview" class="primary" @click="preview = viewingSaved = false">返回编辑</button>
          <RouterLink v-else class="button" to="/workspace/results/preview">查看完整草稿</RouterLink>
        </footer>
      </article>
      <aside class="card">
        <h2>{{ mode === 'recover' ? '回到原任务' : '阅读范围' }}</h2>
        <div class="notice" :class="mode === 'recover' ? 'success' : 'warn'">
          <strong>{{ mode === 'recover' ? '当前会话草稿' : '编辑已暂停' }}</strong>
          <p>仅保留最近 {{ snapshotLimit }} 份快照。退出或刷新页面后草稿和快照会清空。</p>
        </div>
        <dl>
          <dt>材料名称</dt><dd>{{ title || '未命名材料' }}</dd>
          <dt>当前草稿</dt><dd>{{ chapters.length }} 章　·　{{ total }} 字</dd>
          <dt>版本记录</dt><dd>{{ history.length }} 份快照</dd>
          <dt>本地修改</dt><dd>{{ baseline ? differences.length + ' 个章节与快照有差异' : '暂无对照版本' }}</dd>
          <dt>对照版本</dt><dd>
            <select v-if="baseline" aria-label="对照版本" :value="baseline.number" @change="version = Number(($event.target as HTMLSelectElement).value)">
              <option v-for="item in history" :key="item.number" :value="item.number">快照 {{ item.number }}</option>
            </select>
            <template v-else>尚未保存</template>
          </dd>
        </dl>
        <p class="muted">保存本地快照不会向服务端提交材料或修改正式版本。</p>
        <footer class="actions">
          <template v-if="mode === 'recover'">
            <button :disabled="!baseline || !differences.length" @click="restore">恢复此快照</button>
            <button class="primary" :disabled="!baseline" @click="comparing = true">逐章对比并合并</button>
          </template>
          <template v-else>
            <button :disabled="!baseline" @click="comparing = true">比较修改</button>
            <RouterLink v-if="!preview" class="primary button" to="/workspace/writing/restore">核对草稿</RouterLink>
          </template>
        </footer>
      </aside>
    </div>

    <div v-else class="desk canvas" :class="{ wide: !assistant }">
      <aside class="outline">
        <header class="actions">
          <h2>文档大纲</h2>
          <button class="text-button" aria-label="添加章节" @click="add">＋</button>
        </header>
        <ol>
          <li v-for="(chapter, index) in chapters" :key="chapter.id">
            <button :aria-current="index === selected ? 'true' : undefined" @click="selected = index">
              <span>{{ number(index) }}</span>{{ name(chapter) }}
            </button>
          </li>
        </ol>
        <label>本章引用　{{ current.source ? 1 : 0 }}
          <input v-model="current.source" placeholder="填写资料名称与位置" @input="commit()">
        </label>
      </aside>
      <div class="sheet">
        <header class="actions">
          <button :disabled="!undoStack.length || current.locked" @click="undo(true)">撤销</button>
          <button :disabled="!redoStack.length || current.locked" @click="undo(false)">重做</button>
          <span>正文</span>
          <button v-for="[label, mark] in [['加粗','**'],['斜体','*'],['引用','> '],['列表','- ']]" :key="label"
            :disabled="!excerpt || current.locked" @click="replaceSelection(mark + excerpt + (mark.startsWith('*') ? mark : ''))">{{ label }}</button>
          <button v-if="!assistant" @click="assistant = true">编写助手</button>
          <button @click="preview = true">预览</button>
          <button class="primary" :disabled="!dirty" @click="snapshot()">保存快照</button>
        </header>
        <article :key="current.id" class="paper">
          <label class="chapter-heading">
            <span>{{ number(selected) }}</span>
            <input v-model="current.title" aria-label="章节标题" placeholder="输入章节标题" maxlength="120" @input="commit()">
          </label>
          <p v-if="current.instruction" class="muted">{{ current.instruction }}</p>
          <p v-if="current.locked" class="notice warning">已锁定正文。可在 <RouterLink to="/workspace/writing/outline">提纲设置</RouterLink> 中解除。</p>
          <textarea ref="body" :value="current.body" :readonly="current.locked" aria-label="章节正文"
            placeholder="在这里编写本章正文…" spellcheck="false" @select="selectText" @click="selectText" @keyup="selectText"
            @input="editBody(($event.target as HTMLTextAreaElement).value)" />
        </article>
        <footer class="actions muted">
          <span>全文 {{ total }} 字　 本章 {{ count(current.body) }} 字</span>
          <span>第 {{ selected + 1 }} 章 / 共 {{ chapters.length }} 章</span>
        </footer>
      </div>
      <aside v-if="assistant" class="inspector">
        <header class="actions">
          <h2>编写助手</h2>
          <button class="text-button" aria-label="收起编写助手" @click="assistant = false">×</button>
        </header>
        <TabGroup>
          <TabList class="actions tabs">
            <Tab>改写选中段落</Tab>
            <Tab>章节设置</Tab>
            <Tab>版本记录</Tab>
          </TabList>
          <TabPanels>
            <TabPanel>
              <small>选中正文后手动改写，保留原始事实与数字。</small>
              <div class="candidate">
                <strong>{{ reviewing ? '原文 / 改写稿' : '改写稿' }}</strong>
                <p v-if="reviewing" class="body dropped">{{ excerpt }}</p>
                <p v-if="reviewing" class="body success">{{ suggestion }}</p>
                <textarea v-else v-model="suggestion" aria-label="改写稿" placeholder="输入替换内容…" :readonly="current.locked" />
                <p class="source">{{ current.source || '可在大纲下方补充引用线索' }}</p>
                <div class="actions">
                  <button v-if="reviewing" @click="reviewing = false">继续修改</button>
                  <button v-else :disabled="!excerpt" @click="suggestion = excerpt">带入原文</button>
                  <button v-if="reviewing" class="primary" :disabled="current.locked || !excerpt" @click="replaceSelection(suggestion)">采用改写</button>
                  <button v-else class="primary" :disabled="current.locked || !excerpt || !suggestion.trim() || suggestion === excerpt" @click="reviewing = true">比较差异</button>
                </div>
              </div>
              <div class="notice info"><strong>改写稿不会自动应用</strong><p>采用前，请核对新增条件与引用出处。</p></div>
              <label>继续调整<input v-model="current.instruction" placeholder="输入修改要求…" @input="commit()"></label>
            </TabPanel>
            <TabPanel>
              <h3>{{ name(current) }}</h3>
              <div class="actions">
                <button :disabled="!selected" @click="move(-1)">上移</button>
                <button :disabled="selected === chapters.length - 1" @click="move(1)">下移</button>
                <button :disabled="chapters.length === 1 || current.locked" @click="removeChapter">删除本章</button>
              </div>
              <p class="muted">直接修改正文上方的标题即可重命名章节。</p>
              <RouterLink to="/workspace/writing/outline">编辑提纲与锁定设置</RouterLink>
            </TabPanel>
            <TabPanel>
              <p v-if="!history.length">暂无会话快照。</p>
              <div v-for="item in history" :key="item.number" class="actions record">
                <span>快照 {{ item.number }} · {{ item.chapters.length }} 章</span>
                <button @click="version = item.number; comparing = true">比较修改</button>
              </div>
              <p class="muted">正文与最近 {{ snapshotLimit }} 份快照仅保存在本次会话中，刷新或退出时清空。</p>
            </TabPanel>
          </TabPanels>
        </TabGroup>
      </aside>
    </div>
    <p v-if="status" class="notification info" role="status">{{ status }}</p>
  </section>
</template>

<style scoped>
.material-editor {
  --paper-bg:light-dark(#f6f8fb,var(--bg)); --rule:light-dark(#e6e6e6,var(--border));
  --pad:clamp(18px,2.08cqw,48px); --gap:clamp(14px,1.23cqw,28px); --s:clamp(14px,.75cqw,17px);
  container-type:inline-size;min-width:0;overflow-wrap:anywhere
}
.canvas { min-height:calc(100dvh - var(--bar-height) - var(--head-height)); font-size:clamp(16px,.88cqw,20px) }
.canvas :is(button,.button,small,.muted,label,footer,select) {font-size:var(--s)}
.canvas :is(button,.button) {min-height:clamp(40px,2.1cqw,48px);padding-inline:clamp(12px,1.1cqw,26px)}
.canvas :is(h2,h3,p,ol) {margin:0}
.canvas h2 {font-size:clamp(21px,1.06cqw,24px)}
.canvas h3 {font-size:clamp(18px,1.05cqw,24px)}
.canvas :is(small,label) {color:var(--muted)}
.canvas :is(small,label input:not([type=checkbox]),label select) {display:block}
.canvas :is(input:not([type=checkbox]),select) {max-width:100%;width:100%;padding-inline:18px}
.canvas label :is(input:not([type=checkbox]),select) {margin-top:14px;min-height:clamp(42px,2.6cqw,59px)}
.canvas .actions {display:flex;align-items:center;gap:clamp(8px,.8cqw,18px);flex-wrap:wrap}
.canvas .actions > :first-child {margin-right:auto}
.canvas :is(.actions>*,.diff>*,.review>*,.desk>*,.card,.document,.rail,.ledger,.chapter-heading input) {min-width:0}
.canvas .badge {justify-content:center;padding:8px 16px;min-width:clamp(74px,8cqw,182px)}
.canvas .body {white-space:pre-wrap;line-height:1.65}
.canvas pre {font:inherit;overflow-wrap:anywhere}
.canvas .notice {padding:clamp(15px,1cqw,23px);min-height:clamp(82px,5.18cqw,118px);font-size:var(--s);border-radius:13px}
.canvas .notice p {margin-top:10px}
.warn {color:light-dark(#a25616,var(--warning));background:light-dark(#fff5e8,var(--warning-bg))}
.dropped {color:var(--error);background:light-dark(#fff0ee,var(--error-bg))}
.canvas .card {display:flex;flex-direction:column;background:var(--surface);border:1px solid var(--rule);border-radius:18px;padding:var(--pad)}
.card > header {padding-bottom:clamp(18px,1.4cqw,32px);border-bottom:1px solid var(--rule)}
.card > header small {margin-top:clamp(12px,1.05cqw,24px)}
.card > .notice,.card > section {margin:clamp(20px,1.95cqw,44px) 0}
.card > footer.actions {margin-top:auto;padding:var(--pad) 0 18px}
.card > footer.actions :is(.button,button) {min-width:clamp(120px,9cqw,210px)}
.card > .notice + .reading {margin-top:clamp(18px,1cqw,24px)}
.card .reading {min-height:clamp(80px,5cqw,114px)}
.card .reading p {margin:24px 0 10px}
.canvas .notification,[role=alert],.notification {padding:16px 24px;margin:0}

/* 提纲、成果预览及合并记录共用同宽的操作栏。 */
.folio {display:grid;grid-template-columns:minmax(0,1472fr) minmax(0,808fr);background:var(--paper-bg)}
.document,.rail {display:flex;flex-direction:column;border:1px solid var(--rule)}
.folio h2 {color:var(--ink)}
.document {margin:var(--pad) clamp(18px,3.51cqw,80px) clamp(18px,2.3cqw,52px);padding:clamp(20px,2.35cqw,54px) clamp(20px,3.68cqw,84px);background:var(--surface)}
.document > small {border-bottom:1px solid var(--rule);padding-bottom:clamp(14px,1.4cqw,32px)}
.document > h2 {font-size:clamp(23px,1.58cqw,36px);margin:clamp(20px,1.84cqw,42px) 0 clamp(24px,2.6cqw,60px)}
.document .line {min-height:clamp(124px,7.8cqw,178px);padding-bottom:24px}
.document .line.full {min-height:clamp(153px,10.35cqw,236px)}
.document .chapter {text-align:left;background:transparent;border:0;min-height:36px;padding:0;font-weight:600;font-size:clamp(18px,1cqw,23px)}
.document .chapter[aria-current] {color:var(--brand)}
.document .line p {margin-top:18px;color:var(--label);font-size:clamp(16px,.92cqw,21px)}
.document footer {margin-top:auto;border-top:1px solid var(--rule);padding-top:clamp(18px,1.45cqw,33px)}
.rail {padding:clamp(24px,2.72cqw,62px) clamp(18px,2.41cqw,55px);border-width:0 0 0 1px}
.rail h2 {font-size:clamp(22px,1.27cqw,29px);padding-bottom:clamp(22px,1.74cqw,40px);border-bottom:1px solid var(--rule);margin-bottom:clamp(22px,1.97cqw,45px)}
.rail label {font-size:clamp(15px,.79cqw,18px);min-height:clamp(112px,6.49cqw,148px)}
.rail label :is(input:not([type=checkbox]),select) {min-height:clamp(45px,2.76cqw,63px);font-size:clamp(16px,.88cqw,20px)}
.rail label strong {display:flex;align-items:center;gap:10px;color:var(--text);font-size:clamp(17px,.96cqw,22px);font-weight:500;margin-top:14px}
.rail input[type=checkbox] {width:20px;margin:0}
.rail .actions {margin:-25px 0 20px}
.rail .notice {margin-top:auto;min-height:clamp(92px,6.67cqw,152px);font-size:clamp(15px,.83cqw,19px)}
.rail footer {display:grid;grid-template-columns:minmax(0,295fr) minmax(0,380fr);gap:20px;border-top:1px solid var(--rule);margin-top:clamp(24px,2.41cqw,55px);padding-top:clamp(24px,2.33cqw,53px)}
.rail footer > * {min-height:clamp(46px,2.72cqw,62px)}
.ledger {padding:clamp(22px,2.72cqw,62px);background:var(--surface)}
.ledger .result {padding:clamp(20px,1.67cqw,38px);min-height:clamp(205px,11.8cqw,269px);border-radius:16px}
.ledger h2 {margin:24px 0;font-size:clamp(24px,1.4cqw,32px)}
.ledger h3 {margin:clamp(32px,3.5cqw,80px) 0 44px}
.ledger .entry {min-height:135px;border-bottom:1px solid var(--rule)}
.ledger .entry p {margin-top:14px}

/* 并排核对与只读工作区 */
.revision,.paired {background:var(--bg)}
.revision {padding:clamp(24px,2cqw,46px) clamp(20px,3.45cqw,79px)}
.revision .notice.actions {align-items:center}
.revision .notice label {display:flex;align-items:center;gap:12px;white-space:nowrap}
.revision .notice select {margin-top:0;width:auto;min-height:42px}
.diff {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:clamp(20px,1.93cqw,44px);margin-top:clamp(22px,2cqw,46px)}
.diff .card {min-height:clamp(480px,34.2cqw,780px);padding-inline:clamp(20px,2.25cqw,52px)}
.diff .card header button {min-width:clamp(112px,7.68cqw,175px)}
.diff button[aria-pressed=true] {background:var(--accent-bg);color:var(--brand);border-color:transparent}
.diff .card > h3 {margin:var(--pad) 0 30px}
.diff .card > .notice {min-height:clamp(120px,6.88cqw,157px);margin-bottom:clamp(24px,2.8cqw,64px)}
.diff .card > .notice .body {font-size:clamp(16px,.88cqw,20px);margin-top:var(--gap)}
.diff .card > .body {margin-bottom:36px}
.diff .card > footer {margin-top:auto;background:var(--bg);padding:15px 20px;border-radius:10px}
.revision > footer {margin-top:clamp(36px,3.52cqw,80px)}
.revision > footer button {min-width:clamp(120px,9cqw,205px)}
.revision > footer p {margin-top:16px}
.paired {display:grid;grid-template-columns:minmax(0,1310fr) minmax(0,846fr);gap:var(--gap);padding:var(--pad)}
.paired dl {display:grid;grid-template-columns:minmax(0,28fr) minmax(0,72fr);margin:0 0 var(--pad);font-size:var(--s)}
.paired :is(dt,dd) {margin:0;display:flex;align-items:center;min-height:clamp(70px,4.4cqw,100px);border-bottom:1px solid var(--rule)}
.paired dt {color:var(--muted);padding-right:12px}
.paired dd select {width:auto}
.paired aside footer.actions {justify-content:end}
.paired aside footer.actions > :first-child {margin-right:0}
.review {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px;margin:var(--pad) 0 20px}
.review section {padding:clamp(16px,1.32cqw,30px);border-radius:12px;background:light-dark(#f7f8fa,var(--bg));min-height:clamp(310px,21.6cqw,492px)}
.review section + section {background:light-dark(#f0f5ff,var(--accent-bg))}
.review section > small {margin-top:20px;padding-bottom:var(--gap);border-bottom:1px solid var(--rule)}
.review section div {margin-top:var(--gap);min-height:110px}
.review section p {margin-top:12px}

/* 正文工作区 */
.desk {display:grid;grid-template-columns:minmax(0,381fr) minmax(0,1265fr) minmax(0,634fr)}
.desk.wide {grid-template-columns:minmax(0,381fr) minmax(0,1899fr)}
.outline,.inspector {background:var(--bg);padding:clamp(22px,2.1cqw,48px) clamp(18px,1.89cqw,43px)}
.outline {display:flex;flex-direction:column;padding-inline:clamp(12px,.88cqw,20px)}
.outline h2 {font-size:clamp(17px,.92cqw,21px)}
.outline header,.outline label {padding:0 14px}
.outline ol {list-style:none;margin:28px 0;padding:0}
.outline li button {width:100%;align-items:baseline;justify-content:flex-start;text-align:start;border:none;gap:14px;padding:14px;margin-bottom:17px;background:transparent}
.outline li button:hover,.outline li button[aria-current] {background:var(--surface);color:var(--brand)}
.outline label {margin-top:auto;min-height:clamp(104px,10cqw,228px)}
.sheet {display:flex;flex-direction:column;background:var(--surface)}
.sheet header.actions {border-bottom:1px solid var(--rule);min-height:86px;padding:12px clamp(16px,3cqw,68px);font-size:var(--s);gap:10px}
.sheet header.actions button:not(.primary),.tabs button {border:none;padding-inline:6px;background:transparent}
.sheet header.actions > :first-child {margin:0}
.sheet header.actions > span {padding-inline:22px;border-inline:1px solid var(--rule)}
.sheet header.actions button:nth-last-child(2) {margin-left:auto}
.paper {flex:1;margin:clamp(28px,3.8cqw,87px) 10.9% 24px}
.chapter-heading {display:flex;align-items:center;gap:20px;color:var(--text);font-size:clamp(22px,1.55cqw,35px);font-weight:700;margin-bottom:44px}
.chapter-heading span {flex-shrink:0;white-space:nowrap}
.paper .chapter-heading input,.paper textarea {width:100%;margin:0;padding:0 4px;border-color:transparent;line-height:1.5}
.paper input:hover,.paper textarea:hover {border-color:var(--border)}
.paper textarea {display:block;max-height:none;min-height:46dvh;margin-top:24px;font-size:clamp(17px,.92cqw,21px)}
.sheet footer {margin:0 10.9% clamp(30px,5cqw,114px);padding-top:26px;border-top:1px solid var(--rule)}
.tabs.actions {margin:clamp(24px,2cqw,46px) 0 6px;gap:12px}
.tabs.actions > :first-child {margin-right:0}
.tabs button {border-radius:0;min-height:36px}
.tabs button[aria-selected=true] {font-weight:700;border-bottom:2px solid currentColor}
.inspector h3,.inspector .muted {margin:22px 0}
.inspector .candidate {margin:clamp(22px,2.1cqw,48px) 0 clamp(26px,2.68cqw,61px);background:var(--surface);border-radius:15px;border:1px solid var(--rule);padding:var(--gap);min-height:clamp(358px,21cqw,478px)}
.candidate strong {display:block;font-size:var(--s);color:var(--brand);margin:8px 0 24px}
.candidate .body {padding:12px;margin-bottom:12px}
.candidate textarea {border-color:transparent;padding:0;min-height:clamp(125px,6.7cqw,153px)}
.candidate .source {background:var(--bg);border-radius:10px;padding:15px 20px;font-size:var(--s);margin:24px 0 clamp(24px,2cqw,46px)}
.candidate .actions button {flex:1}
.candidate .actions .primary {flex:2}
.inspector label {margin-top:clamp(36px,3cqw,68px)}
.record {border-bottom:1px solid var(--rule);padding:14px 0}
@container (max-width:1420px) {
  .desk,.desk.wide {grid-template-columns:minmax(190px,24%) minmax(0,1fr)}
  .inspector {grid-column:1/-1}
  .paper {margin:36px 6%}
  .rail footer {gap:10px}
  .card > footer.actions :is(.button,button) {min-width:0}
}
@container (max-width:1020px) {
  .folio,.paired,.desk,.desk.wide {grid-template-columns:minmax(0,1fr)}
  .outline ol {max-height:160px;overflow-y:auto;margin:12px 0}
  .outline label {min-height:0}
  .outline li button {margin-bottom:6px}
  .document {margin:16px}
  .rail {border:0}
  .revision .notice.actions {align-items:start}
  .revision .notice.actions > div {width:100%}
}
@container (max-width:720px) {
  .diff,.review {grid-template-columns:minmax(0,1fr)}
  .diff .card,.review section {min-height:0}
  .paper {margin:24px 16px}
  .paper textarea {min-height:34dvh;margin-top:16px}
  .sheet footer {margin:0 16px 20px}
  .card > footer.actions {padding-bottom:0}
  .rail footer {grid-template-columns:minmax(0,1fr)}
  .revision,.paired {padding:12px}
  .chapter-heading {margin-bottom:18px}
}
</style>
