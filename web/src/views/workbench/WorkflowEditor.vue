<script setup lang="ts">
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'

type Point = { x: number; y: number }
type Step = Point & { id: number; title: string; input: string; output: string; kind?: string }
type Branch = 'yes' | 'fallback'
type Edge = { from: number; to: number; branch?: Branch }
type Graph = { nodes: Step[]; edges: Edge[] }
type Snapshot = { text: string; selected?: number }
type Issue = { message: string; id?: number }

const model = defineModel<string>({ required: true })
const props = withDefaults(defineProps<{ mode?: string }>(), { mode: 'canvas' })
const route = useRoute()
// 这些类型只用于标注草稿。可用版本与执行权限仍须由服务端核验。
const catalog = [
  ['开始', '映射流程输入'], ['结束', '校验必需输出'], ['智能体', '调用已发布助手'], ['多智能体协同', '受控计划与委派'],
  ['模型调用', '使用已批准模型'], ['知识检索', '返回证据集合'], ['资料解析', '读取文档版本'], ['事实提取', '仅产生候选'],
  ['指标计算', '检查单位与缺失'], ['技能', '绑定方法版本'], ['工具', '执行白名单操作'], ['条件判断', '设置默认分支'],
  ['并行', '限定并行上限'], ['合并', '明确汇合规则'], ['变量赋值', '更新版本化变量'], ['数据变换', '使用注册映射'],
  ['人工确认', '创建人工待办'], ['审核', '记录审核问题'], ['成果生成', '检查出件权限'], ['子工作流', '禁止递归引用'],
].map(([name, summary], i) => ({ code: 'N' + String(i + 1).padStart(2, '0'), name, summary }))
const query = ref('')
const category = ref('全部节点')
const groups: Record<string,string[]> = {
  '全部节点': [],
  '流程控制': ['N01','N02','N12','N13','N14','N20'],
  '智能与工具': ['N03','N04','N05','N10','N11'],
  '数据处理': ['N06','N07','N08','N09','N15','N16'],
  '人工与成果': ['N17','N18','N19'],
}
const visibleTypes = computed(() => catalog.filter(item =>
  (!groups[category.value].length || groups[category.value].includes(item.code)) &&
  (item.code + item.name + item.summary).includes(query.value.trim().toUpperCase())))
const chosen = ref(catalog[11])
const name = ref(chosen.value.name)
const draftInput = ref('')
const draftOutput = ref('')
const defaultTarget = ref<number>()
const zoom = ref(1)
const port = ref<HTMLSelectElement>()
const paused = ref(new Set<number>())
const graph = ref<Graph>({ nodes: [], edges: [] })
const selected = ref<number>()
const target = ref<number>()
const viewport = ref<HTMLElement>()
const invalidDraft = ref(false)
const previous = ref<Snapshot[]>([])
const future = ref<Snapshot[]>([])
const status = ref('')
const issue = ref<Issue>()
const drag = shallowRef<{ pointer: number; start: Point; node: Step; origin: Point }>()
const width = 272
const height = 140
const lookup = computed(() => new Map(graph.value.nodes.map(node => [node.id, node])))
const current = computed(() => lookup.value.get(selected.value ?? 0))
const incoming = computed(() => graph.value.edges.filter(edge => edge.to === selected.value)
  .map(edge => lookup.value.get(edge.from)!))
const cursor = computed(() => graph.value.nodes.findIndex(n => n.id === selected.value))
const outgoing = computed(() => graph.value.edges.filter(edge => edge.from === selected.value))
const candidates = computed(() => graph.value.nodes.filter(node => node.id !== selected.value &&
  !outgoing.value.some(edge => edge.to === node.id)))
const bounds = computed(() => ({
  width: Math.max(0, ...graph.value.nodes.map(node => node.x + width + 40)) + 'px',
  height: Math.max(0, ...graph.value.nodes.map(node => node.y + height + 40)) + 'px',
}))
let lastText = ''
let editing = ''

// 草稿只包含布局和文本。外部切换草稿时，先清除旧的节点、拖动状态和撤销记录。
function read(text: string): Graph {
  if (!text) return { nodes: [], edges: [] }
  const value = JSON.parse(text) as Graph
  if (!Array.isArray(value.nodes) || !Array.isArray(value.edges)) throw Error()
  const ids = new Set<number>()
  const pairs = new Set<string>()
  const nodes = value.nodes.map(({ id, x, y, title, input, output, kind }) => {
    if (!Number.isSafeInteger(id) || id < 1 || ids.has(id) ||
      ![x, y].every(v => Number.isFinite(v) && v >= 0) ||
      ![title, input, output].every(v => typeof v === 'string') ||
      (kind !== undefined && !catalog.some(type => type.code === kind))) throw Error()
    ids.add(id)
    return { id, x, y, title, input, output, kind }
  })
  const edges = value.edges.map(({ from, to, branch }) => {
    if (!ids.has(from) || !ids.has(to) || from === to || pairs.has(from + '/' + to)) throw Error()
    if (branch !== undefined && branch !== 'yes' && branch !== 'fallback') throw Error()
    pairs.add(from + '/' + to)
    return { from, to, branch }
  })
  return { nodes, edges }
}

function select(id?: number) {
  selected.value = id
  target.value = undefined
  editing = ''
}
function resetNotice() {
  issue.value = undefined
  status.value = ''
}
watch(model, text => {
  if (text === lastText) return
  lastText = text
  previous.value = []
  future.value = []
  drag.value = undefined
  paused.value.clear()
  defaultTarget.value = undefined
  resetNotice()
  try {
    graph.value = read(text)
    invalidDraft.value = false
  } catch {
    graph.value = { nodes: [], edges: [] }
    invalidDraft.value = true
  }
  const requested = Number(route.query.node)
  select(lookup.value.has(requested) ? requested : graph.value.nodes[0]?.id)
}, { immediate: true })

// 拖动结束后记录一个操作，同一输入框连续键入合并为一次编辑。
function commit(field = '') {
  const text = graph.value.nodes.length ? JSON.stringify(graph.value) : ''
  if (text === lastText) return
  if (!field || editing !== field) {
    previous.value.push({ text: lastText, selected: selected.value })
    if (previous.value.length > 80) previous.value.shift()
  }
  editing = field
  future.value = []
  resetNotice()
  lastText = text
  model.value = text
}
function restore(source: Snapshot[], destination: Snapshot[]) {
  const saved = source.pop()
  if (!saved) return
  destination.push({ text: lastText, selected: selected.value })
  drag.value = undefined
  resetNotice()
  graph.value = read(saved.text)
  select(saved.selected)
  lastText = saved.text
  model.value = saved.text
}
function focusNode(id: number) {
  select(id)
  void nextTick(() => {
    const button = viewport.value?.querySelector<HTMLElement>('[data-node="' + id + '"]')
    button?.focus({ preventScroll: true })
    button?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  })
}
function add(fromCatalog = false) {
  const nodes = graph.value.nodes
  const id = Math.max(0, ...lookup.value.keys()) + 1
  const columns = Math.max(1, Math.floor(((viewport.value?.clientWidth ?? 1200) + 40) / (width + 108)))
  let slot = 0
  let x: number, y: number
  do {
    x = 36 + slot % columns * (width + 108)
    y = 48 + Math.floor(slot / columns) * (height + 74)
    slot++
  } while (nodes.some(n => Math.abs(n.x - x) < width + 16 && Math.abs(n.y - y) < height + 16))
  const title = fromCatalog ? name.value.trim() : '节点 ' + id
  nodes.push({ id, x, y, title, input: fromCatalog ? draftInput.value.trim() : '',
    output: fromCatalog ? draftOutput.value.trim() : '', kind: fromCatalog ? chosen.value.code : undefined })
  if (fromCatalog && chosen.value.code === 'N12' && defaultTarget.value && lookup.value.has(defaultTarget.value)) {
    graph.value.edges.push({ from: id, to: defaultTarget.value, branch: 'fallback' })
  }
  commit()
  focusNode(id)
  if (fromCatalog) status.value = '已将「' + title + '」添加到当前草稿。'
}
function remove() {
  const id = selected.value
  if (id) paused.value.delete(id)
  graph.value.nodes = graph.value.nodes.filter(n => n.id !== id)
  graph.value.edges = graph.value.edges.filter(e => e.from !== id && e.to !== id)
  commit()
  select(graph.value.nodes.at(-1)?.id)
}
function edit(field: 'title' | 'input' | 'output', event: Event) {
  if (!current.value) return
  current.value[field] = (event.target as HTMLInputElement).value
  commit(field)
}
function connect() {
  if (!current.value || !candidates.value.some(n => n.id === target.value)) return
  graph.value.edges.push({ from: current.value.id, to: target.value! })
  commit()
  target.value = undefined
}
function disconnect(edge: Edge) {
  graph.value.edges = graph.value.edges.filter(e => e !== edge)
  commit()
}
function wire(edge: Edge) {
  const a = lookup.value.get(edge.from)!
  const b = lookup.value.get(edge.to)!
  const start = a.x + width
  const y = a.y + height / 2
  const end = b.y + height / 2
  const path = 'M' + start + ' ' + y
  if (b.x > start + 32) return path + ' H' + (b.x + start) / 2 + ' V' + end + ' H' + b.x
  return path + ' h22 V' + (Math.max(a.y, b.y) + height + 24) + ' H' + (b.x - 22) + ' V' + end + ' H' + b.x
}
function start(node: Step, event: PointerEvent) {
  if (event.button !== 0 || drag.value) return
  select(node.id)
  const handle = event.currentTarget as HTMLElement
  handle.setPointerCapture(event.pointerId)
  drag.value = { pointer: event.pointerId, node, start: { x: event.clientX, y: event.clientY }, origin: { x: node.x, y: node.y } }
}
function move(event: PointerEvent) {
  const action = drag.value
  if (action?.pointer !== event.pointerId) return
  action.node.x = Math.max(28, Math.round(action.origin.x + (event.clientX - action.start.x) / zoom.value))
  action.node.y = Math.max(12, Math.round(action.origin.y + (event.clientY - action.start.y) / zoom.value))
}
function finish(event?: PointerEvent) {
  const action = drag.value
  if (!action || (event && event.pointerId !== action.pointer)) return
  drag.value = undefined
  if (event?.type === 'pointerup') commit()
  else Object.assign(action.node, action.origin)
}
function nudge(node: Step, event: KeyboardEvent) {
  const delta: Record<string, Point> = {
    ArrowLeft: { x: -8, y: 0 }, ArrowRight: { x: 8, y: 0 }, ArrowUp: { x: 0, y: -8 }, ArrowDown: { x: 0, y: 8 },
  }
  const change = delta[event.key]
  if (!change || drag.value) return
  event.preventDefault()
  select(node.id)
  node.x = Math.max(28, node.x + change.x)
  node.y = Math.max(12, node.y + change.y)
  commit()
  focusNode(node.id)
}
function check(): Issue[] {
  const { nodes, edges } = graph.value
  if (!nodes.length) return [{ message: '请先添加节点。' }]
  const problems: Issue[] = []
  const incoming = new Set(edges.map(e => e.to))
  const next = new Map(nodes.map(node => [node.id, [] as number[]]))
  for (const edge of edges) next.get(edge.from)!.push(edge.to)
  // 灰色节点仍在当前搜索路径上。沿有向边遇到它才是循环，多个分支共用下游节点合法。
  const active = new Set<number>()
  const done = new Set<number>()
  function cycle(id: number): number | undefined {
    if (active.has(id)) return id
    if (done.has(id)) return
    active.add(id)
    for (const to of next.get(id)!) {
      const hit = cycle(to)
      if (hit !== undefined) return hit
    }
    active.delete(id)
    done.add(id)
  }
  for (const node of nodes) {
    const id = cycle(node.id)
    if (id !== undefined) {
      problems.push({ id, message: '节点 ' + id + ' 存在循环连线，请断开回路。' })
      break
    }
  }
  for (const { id, title, input, output, kind } of nodes) {
    if (!title.trim()) problems.push({ id, message: '节点 ' + id + ' 缺少名称。' })
    if (nodes.length > 1 && !incoming.has(id) && !next.get(id)!.length) problems.push({ id, message: '「' + title + '」尚未连接。' })
    if (next.get(id)!.length && !output.trim()) problems.push({ id, message: '「' + title + '」缺少输出变量。' })
    if (incoming.has(id) && !input.trim()) problems.push({ id, message: '「' + title + '」缺少输入变量。' })
    if (kind === 'N12') {
      const paths = edges.filter(edge => edge.from === id)
      if (!paths.some(edge => edge.branch === 'yes')) problems.push({ id, message: '「' + title + '」缺少条件成立分支。' })
      if (!paths.some(edge => edge.branch === 'fallback')) problems.push({ id, message: '「' + title + '」缺少默认分支。' })
      if (paths.length > 2) problems.push({ id, message: '「' + title + '」存在多余的下游连线。' })
    }
  }
  return problems
}
const problems = computed(check)
const currentProblems = computed(() => problems.value.filter(item => item.id === selected.value))
const otherNodes = computed(() => graph.value.nodes.filter(node => node.id !== selected.value))
const condition = computed(() => current.value?.kind === 'N12')
const branches = [{ key: 'yes', label: '条件为真' }, { key: 'fallback', label: '默认分支' }] as const
const branchTaken = (key: Branch, to: number) => outgoing.value.some(edge => edge.to === to && edge.branch && edge.branch !== key)
const branchTarget = (key: Branch) => outgoing.value.find(edge => edge.branch === key)?.to
const describe = (node: Step) => String(node.id).padStart(2, '0') + '　' + (node.title || '未命名')
const selectedLabel = computed(() => current.value ? describe(current.value) : '尚未选择节点')
const view = (slug: string) => ({ path: '/workspace/workflows/' + slug, query: { node: selected.value } })
const nextNodes = computed(() => outgoing.value.map(edge => lookup.value.get(edge.to)!))
const inspectors = computed(() => [
  ['上游输出', incoming.value.map(node => describe(node) + ' / ' + (node.output || '未设置')).join('、')],
  ['输入变量', current.value?.input],
  ['输出变量', current.value?.output],
  ['下游节点', nextNodes.value.map(describe).join('、')],
])
const ports = computed(() => {
  const rows = incoming.value.map(node => ({ label: node.output || '上游输出', value: describe(node), id: node.id }))
  if (!rows.length) rows.push({ label: '上游输出', value: '未连接', id: 0 })
  rows.push({ label: '输入变量', value: current.value?.input || '未设置', id: 0 })
  if (!current.value || condition.value) {
    for (const branch of branches) {
      const to = branchTarget(branch.key)
      rows.push({ label: branch.label, value: to ? describe(lookup.value.get(to)!) : '未连接', id: to ?? 0 })
    }
  } else {
    rows.push({ label: '输出变量', value: current.value.output || '未设置', id: 0 })
    for (const node of nextNodes.value) rows.push({ label: '下游节点', value: describe(node), id: node.id })
  }
  return rows
})
const records = computed(() => {
  const { nodes, edges } = graph.value
  const conditionCount = nodes.filter(node => node.kind === 'N12').length
  return [
    ['连线检查', nodes.length + ' 个节点，' + edges.length + ' 条连线。', nodes.length ? '已检查' : '待添加'],
    ['输入与输出', '核对有连线节点的必填变量，类型仍需服务端检查。', nodes.length ? '已检查' : '待填写'],
    ['条件分支', '检查条件节点的成立分支与默认分支。', conditionCount ? conditionCount + ' 个节点' : '未配置'],
    ['正式出件', '仍由中央服务核验签核。', '强制检查'],
  ]
})
function setBranch(key: Branch, event: Event) {
  const to = Number((event.target as HTMLSelectElement).value)
  if (!current.value || !condition.value) return
  const previous = outgoing.value.find(edge => edge.branch === key)
  if (previous) graph.value.edges = graph.value.edges.filter(edge => edge !== previous)
  if (to) {
    const existing = outgoing.value.find(edge => edge.to === to)
    if (existing) existing.branch = key
    else graph.value.edges.push({ from: current.value.id, to, branch: key })
  }
  commit()
}
function choose(item: typeof catalog[number]) {
  chosen.value = item
  name.value = item.name
  draftInput.value = draftOutput.value = ''
  defaultTarget.value = undefined
  resetNotice()
}
function useSource(event: Event) {
  const node = lookup.value.get(Number((event.target as HTMLSelectElement).value))
  if (!node || !current.value) return
  if (!incoming.value.includes(node)) graph.value.edges.push({ from: node.id, to: current.value.id })
  current.value.input = node.output
  commit()
}
function togglePause() {
  const id = selected.value
  if (!id) return
  if (paused.value.has(id)) paused.value.delete(id)
  else paused.value.add(id)
}
function nextPause() {
  const next = graph.value.nodes.slice(cursor.value + 1).find(node => paused.value.has(node.id))
  if (next) select(next.id)
  else status.value = '后续节点没有检查断点。'
}
// 按入度分层排列，循环依赖剩下的节点单独放在最后一列，留给用户修复。
function arrange() {
  const waiting = new Set(lookup.value.keys())
  let column = 0
  while (waiting.size) {
    const blocked = new Set(graph.value.edges.filter(edge => waiting.has(edge.from)).map(edge => edge.to))
    const ready = [...waiting].filter(id => !blocked.has(id))
    const layer = ready.length ? ready : [...waiting]
    const space = Math.min(380, Math.max(208, 760 / layer.length))
    layer.forEach((id, row) => {
      const node = lookup.value.get(id)!
      node.x = 48 + column * 410
      node.y = Math.round(Math.max(36, 320 - (layer.length - 1) * space / 2) + row * space)
      waiting.delete(id)
    })
    column++
  }
  commit()
  viewport.value?.scrollTo(0, 0)
}
watch(() => props.mode, resetNotice)
function validate() {
  issue.value = problems.value[0]
  status.value = issue.value?.message ?? '本地结构校验通过。草稿未执行、未提交。'
}
</script>

<template>
  <section class="workflow v3-split" :class="mode" aria-label="工作流节点画布" @keydown.esc="finish()">
    <p v-if="invalidDraft" role="alert">无法读取当前流程草稿。请切换草稿后重试，原内容已保留。</p>

    <template v-else-if="mode === 'debug'">
      <aside class="trace-list" aria-label="草稿节点">
        <h2>执行记录</h2>
        <p v-if="!graph.nodes.length" class="muted">暂无执行记录。请先在<RouterLink to="/workspace/workflows/canvas">画布</RouterLink>添加节点。</p>
        <button v-for="node in graph.nodes" :key="node.id" type="button" :aria-pressed="selected === node.id"
          @click="select(node.id); resetNotice()">
          <b>{{ node.id }}</b><span>{{ node.title || '未命名' }}</span>
          <small>{{ paused.has(node.id) ? '检查断点' : selected === node.id ? '正在查看' : '未执行' }}</small>
        </button>
        <p class="muted">按草稿顺序检查，不写入正式任务。</p>
      </aside>
      <div class="debug-main">
        <div class="spread">
          <h2>{{ selectedLabel }}</h2>
          <button type="button" class="pause" :aria-pressed="selected ? paused.has(selected) : false"
            :disabled="!current" @click="togglePause">{{ selected && paused.has(selected) ? '取消断点' : '设置断点' }}</button>
        </div>
        <h3>输入变量</h3>
        <dl>
          <div v-for="[label, value] in inspectors" :key="label" class="spread">
            <dt>{{ label }}</dt><dd>{{ value || '未设置' }}</dd>
          </div>
        </dl>
        <div class="note caution" role="status">
          <b>{{ status || currentProblems[0]?.message || (current ? '本地检查' : '请选择要检查的节点') }}</b>
          <p>断点仅用于浏览草稿。未连接调试服务，无法执行节点或预判分支。</p>
        </div>
        <div class="button-row" v-if="current">
          <button type="button" :disabled="cursor <= 0" @click="select(graph.nodes[cursor - 1].id); resetNotice()">上一个节点</button>
          <button type="button" :disabled="cursor >= graph.nodes.length - 1" @click="select(graph.nodes[cursor + 1].id); resetNotice()">下一个节点</button>
          <button type="button" :disabled="!paused.size" @click="nextPause">下一断点</button>
        </div>
        <RouterLink v-else class="button" to="/workspace/workflows/nodes">添加节点</RouterLink>
      </div>
      <aside class="debug-ports" aria-label="变量检查器">
        <h2>端口映射</h2>
        <div v-for="(row, index) in ports" :key="index" class="port">
          <span>{{ row.label }}</span>
          <button v-if="row.id" type="button" @click="select(row.id); resetNotice()">{{ row.value }}</button>
          <div v-else>{{ row.value }}</div>
        </div>
        <div class="note info">
          <b>本地草稿检查</b>
          <p>修改连线后须重新校验，当前发布版不受影响。</p>
        </div>
        <RouterLink class="button primary" :to="view('mapping')">编辑变量映射</RouterLink>
      </aside>
    </template>

    <template v-else-if="mode === 'canvas'">
      <div class="board">
        <div class="tools">
          <button type="button" @click="add()"><span aria-hidden="true">＋</span>添加节点</button>
          <button type="button" :disabled="!previous.length" @click="restore(previous, future)">撤销</button>
          <button type="button" :disabled="!future.length" @click="restore(future, previous)">重做</button>
          <button type="button" :disabled="!graph.nodes.length" @click="arrange">自动布局</button>
          <select v-model="zoom" aria-label="缩放">
            <option v-for="ratio in [0.5, 0.75, 1, 1.25, 1.5]" :key="ratio" :value="ratio">缩放　{{ ratio * 100 }}%</option>
          </select>
          <button type="button" class="primary" @click="validate">校验</button>
        </div>
        <div ref="viewport" class="viewport" tabindex="0" aria-label="流程画布，可用方向键移动选中的节点">
          <div v-if="!graph.nodes.length" class="blank">
            <strong>从第一个节点开始</strong>
            <p>添加节点后，拖动卡片调整位置，在节点属性中建立连线。</p>
            <RouterLink class="button" to="/workspace/workflows/nodes">从节点目录选择</RouterLink>
          </div>
          <div v-else class="stage" :style="{ ...bounds, zoom }">
            <svg width="100%" height="100%" aria-hidden="true">
              <g v-for="edge in graph.edges" :key="edge.from + '-' + edge.to">
                <path :d="wire(edge)" />
                <text v-if="edge.branch" :x="lookup.get(edge.to)!.x - 40" :y="lookup.get(edge.to)!.y + height/2 - 14"
                  :fill="edge.branch === 'yes' ? 'var(--success)' : 'var(--warning)'">{{ edge.branch === 'yes' ? '是' : '否' }}</text>
              </g>
            </svg>
            <button v-for="node in graph.nodes" :key="node.id" type="button" class="step" :data-node="node.id"
              :aria-pressed="selected === node.id" :style="{ left: node.x+'px', top: node.y+'px', width: width+'px', height: height+'px' }"
              @pointerdown="start(node, $event)" @pointermove="move" @pointerup="finish" @lostpointercapture="finish"
              @pointercancel="finish" @keydown="nudge(node, $event)" @click="select(node.id)">
              <span>{{ String(node.id).padStart(2,'0') }}</span><strong>{{ node.title || '未命名' }}</strong>
              <small>{{ node.input || '输入' }} → {{ node.output || '输出' }}</small>
            </button>
          </div>
        </div>
        <div class="result note spread" :class="issue ? 'caution' : 'info'" role="status">
          <div>
            <b>{{ status || graph.nodes.length + ' 个节点 · ' + graph.edges.length + ' 条连线' }}</b>
            <p>仅在当前会话编辑草稿，校验不会执行工作流。</p>
          </div>
          <button v-if="issue?.id" type="button" @click="focusNode(issue.id)">定位节点</button>
          <RouterLink v-else class="button" to="/workspace/workflows/validate">校验结果</RouterLink>
        </div>
      </div>
      <aside class="properties" aria-label="节点属性">
        <h2>{{ condition ? '条件分支' : '节点属性' }}</h2>
        <p class="muted">{{ current ? selectedLabel : '添加或选择一个节点，编辑名称和变量。' }}</p>
        <template v-if="current">
          <label>节点名称<input :value="current.title" maxlength="80" @input="edit('title', $event)" @blur="editing = ''"></label>
          <label>输入变量<input :value="current.input" maxlength="120" placeholder="有上游节点时必填" @input="edit('input', $event)" @blur="editing = ''"></label>
          <label>输出变量<input :value="current.output" maxlength="120" placeholder="有下游节点时必填" @input="edit('output', $event)" @blur="editing = ''"></label>
          <template v-if="condition">
            <label v-for="branch in branches" :key="branch.key">{{ branch.label }}
              <select :value="branchTarget(branch.key) || ''" @change="setBranch(branch.key, $event)">
                <option value="">不连接</option>
                <option v-for="node in otherNodes" :key="node.id" :value="node.id"
                  :disabled="branchTaken(branch.key, node.id)">{{ describe(node) }}</option>
              </select>
            </label>
          </template>
          <template v-else>
            <label>连接到
              <select v-model="target" :disabled="!candidates.length">
                <option :value="undefined">{{ candidates.length ? '选择下游节点' : '没有可连接的节点' }}</option>
                <option v-for="node in candidates" :key="node.id" :value="node.id">{{ describe(node) }}</option>
              </select>
            </label>
            <button type="button" class="primary" :disabled="!target" @click="connect">建立连线</button>
          </template>
          <div v-for="edge in outgoing" :key="edge.to" class="spread">
            <span>→ {{ edge.to }}　{{ lookup.get(edge.to)?.title }}</span>
            <button type="button" @click="disconnect(edge)">断开连线</button>
          </div>
          <button type="button" class="remove" @click="remove">删除节点</button>
        </template>
        <nav class="spread" aria-label="工作流编辑">
          <RouterLink to="/workspace/workflows/nodes">节点目录</RouterLink>
          <RouterLink :to="view('debug')">隔离调试</RouterLink>
          <RouterLink to="/workspace/workflows/validate">校验结果</RouterLink>
        </nav>
        <RouterLink class="button primary" :to="view('mapping')">变量映射</RouterLink>
      </aside>
    </template>
    <template v-else-if="mode === 'nodes'">
      <div class="sheet">
        <h2>添加已注册节点</h2>
        <p class="muted">{{ visibleTypes.length }} 种节点　/　当前草稿　/　选择节点查看配置</p>
        <div class="filters">
          <input v-model="query" type="search" aria-label="检索目录" placeholder="按名称或节点编号查找">
          <select v-model="category" aria-label="筛选节点类型">
            <option v-for="(_, group) in groups" :key="group">{{ group }}</option>
          </select>
          <button type="button" @click="category = '全部节点'; query = ''">重置筛选</button>
        </div>
        <p v-if="!visibleTypes.length">未找到匹配节点，请更换关键词。</p>
        <div class="catalog">
          <button v-for="item in visibleTypes" :key="item.code" type="button" :aria-pressed="chosen.code === item.code"
            @click="choose(item)">
            <span>{{ item.code }}</span><strong>{{ item.name }}</strong><small>{{ item.summary }}</small>
          </button>
        </div>
      </div>
      <aside class="rail" aria-label="节点配置">
        <h2>{{ chosen.name }} {{ chosen.code }}</h2>
        <label>节点名称<input v-model="name" maxlength="80"></label>
        <label>输入<input v-model="draftInput" maxlength="120" placeholder="输入变量"></label>
        <label>输出<input v-model="draftOutput" maxlength="120" placeholder="输出变量"></label>
        <label v-if="chosen.code === 'N12'">默认分支
          <select v-model="defaultTarget">
            <option :value="undefined">稍后在画布连接</option>
            <option v-for="node in graph.nodes" :key="node.id" :value="node.id">{{ describe(node) }}</option>
          </select>
        </label>
        <div v-else class="detail">节点用途<b>{{ chosen.summary }}</b></div>
        <div role="status" class="note" :class="status ? 'success' : 'danger'">
          {{ status || '连接时检查输入类型，禁止自由脚本和未注册执行器。此处仅编排草稿，注册版本待服务端核验。' }}
        </div>
        <div class="actions">
          <RouterLink class="button" :to="view('canvas')">{{ status ? '回到画布' : '取消' }}</RouterLink>
          <button type="button" class="primary" :disabled="!name.trim()" @click="add(true)">添加到画布</button>
        </div>
      </aside>
    </template>
    <template v-else-if="mode === 'mapping'">
      <div class="sheet">
        <h2>{{ condition ? '连接条件节点的输入' : '连接节点的输入' }}</h2>
        <p class="muted">当前草稿 · {{ selectedLabel }}
          <RouterLink v-if="!current" to="/workspace/workflows/nodes">前往节点目录</RouterLink>
        </p>
        <div class="fields">
          <label>目标节点
            <select ref="port" aria-label="目标节点" :value="selected || ''" :disabled="!graph.nodes.length"
              @change="select(Number(($event.target as HTMLSelectElement).value)); resetNotice()">
              <option v-if="!graph.nodes.length" value="">请先添加节点</option>
              <option v-for="node in graph.nodes" :key="node.id" :value="node.id">{{ describe(node) }}</option>
            </select>
            <small>在草稿中选择接收输入的节点</small>
          </label>
          <label>上游输出
            <select aria-label="上游输出" :value="incoming.find(node => node.output && node.output === current?.input)?.id || ''"
              :disabled="!otherNodes.length" @change="useSource">
              <option value="" disabled>选择来源节点和输出变量</option>
              <option v-for="node in otherNodes" :key="node.id" :value="node.id" :disabled="!node.output.trim()">
                {{ describe(node) }} · {{ node.output || '未设置输出' }}
              </option>
            </select>
            <small>选择后将建立连线，并复制变量名。已有的其他连线仍保留。</small>
          </label>
          <template v-if="condition || !current">
            <label v-for="branch in branches" :key="branch.key">{{ branch.label }}
              <select :aria-label="branch.label" :value="branchTarget(branch.key) || ''" :disabled="!otherNodes.length"
                @change="setBranch(branch.key, $event)">
                <option value="">不连接</option>
                <option v-for="node in otherNodes" :key="node.id" :value="node.id"
                  :disabled="branchTaken(branch.key, node.id)">{{ describe(node) }}</option>
              </select>
              <small>{{ branch.key === 'yes' ? '条件满足时进入' : '条件不满足时进入' }}</small>
            </label>
          </template>
          <template v-else>
            <div><label>下游节点
              <select v-model="target" :disabled="!candidates.length">
                <option :value="undefined">{{ candidates.length ? '选择下游节点' : '没有可连接的节点' }}</option>
                <option v-for="node in candidates" :key="node.id" :value="node.id">{{ describe(node) }}</option>
              </select>
            </label>
            <button type="button" :disabled="!target" @click="connect">建立连线</button></div>
          </template>
          <div v-if="incoming.length || outgoing.length">
            <div v-for="node in incoming" :key="node.id" class="spread">
              <span>上游　{{ describe(node) }}</span>
              <button type="button" @click="select(node.id)">查看上游</button>
            </div>
            <div v-for="edge in outgoing" :key="edge.to" class="spread">
              <span>下游　{{ describe(lookup.get(edge.to)!) }}</span>
              <button type="button" @click="select(edge.to)">查看下游</button>
              <button type="button" @click="disconnect(edge)">断开连线</button>
            </div>
          </div>
        </div>
      </div>
      <aside class="rail" aria-label="映射检查">
        <h2>映射检查</h2>
        <div class="detail">目标端口<b>{{ selectedLabel }} · {{ current?.input || '输入变量' }}</b></div>
        <label>输入变量<input :value="current?.input || ''" :disabled="!current" maxlength="120" placeholder="连接上游输出或填写变量名" @input="edit('input', $event)" @blur="editing = ''"></label>
        <label>输出变量<input :value="current?.output || ''" :disabled="!current" maxlength="120" placeholder="供下游节点选择" @input="edit('output', $event)" @blur="editing = ''"></label>
        <div class="detail">冲突处理<b>返回具体端口</b></div>
        <div class="note" :class="issue ? 'caution' : 'success'" role="status">
          {{ status || '仅记录节点和变量名称，不执行脚本。上游名称修改后请重新核对映射。' }}
          <button v-if="issue?.id" type="button" @click="select(issue.id); port?.focus()">定位端口</button>
        </div>
        <div class="actions">
          <RouterLink class="button" :to="view('canvas')">返回画布</RouterLink>
          <button type="button" class="primary" @click="validate">保存映射并校验</button>
        </div>
      </aside>
    </template>
    <template v-else>
      <div class="sheet">
        <div class="summary" :class="problems.length ? 'caution' : 'success'">
          <span>{{ problems.length ? '待处理' : '已通过' }}</span>
          <h2>{{ problems.length ? '当前草稿有 ' + problems.length + ' 项待处理' : '本地结构校验通过' }}</h2>
          <p>{{ problems[0]?.message || '已检查节点、连线、输入输出变量和条件分支。' }}
            <RouterLink v-if="!graph.nodes.length" to="/workspace/workflows/nodes">选择节点</RouterLink>
          </p>
        </div>
        <h3>处理记录</h3>
        <div v-for="[label, detail, result] in records" :key="label" class="record spread">
          <div><b>{{ label }}</b><p>{{ detail }}</p></div>
          <span :class="result === '已检查' ? 'success' : 'info'">{{ result }}</span>
        </div>
        <div v-for="(problem, index) in problems.filter(item => item.id)" :key="index" class="spread">
          <span>{{ problem.message }}</span>
          <button v-if="problem.id" type="button" @click="select(problem.id)">查看节点 {{ problem.id }}</button>
        </div>
      </div>
      <aside class="rail" aria-label="编译结果">
        <h2>编译结果</h2>
        <div class="detail">草稿版本<b>当前会话草稿</b></div>
        <div class="detail">调试记录<b><RouterLink to="/workspace/workflows/debug">查看草稿变量</RouterLink></b></div>
        <div class="detail">发布状态<b>未读取服务端状态</b></div>
        <div v-if="current" class="detail">{{ selectedLabel }}
          <div class="button-row">
            <RouterLink class="button" :to="view('mapping')">编辑变量映射</RouterLink>
            <button type="button" @click="validate">重新校验</button>
          </div>
        </div>
        <div class="note success" role="status">{{ status || '这里只检查本地草稿。服务端尚未编译，发布前须独立核验。' }}</div>
        <div class="actions">
          <RouterLink class="button" :to="view('canvas')">返回画布</RouterLink>
          <RouterLink class="button primary" to="/workspace/workflows/publish">进入发布检查</RouterLink>
        </div>
      </aside>
    </template>
  </section>
</template>

<style scoped>
.workflow { min-width: 0; overflow-wrap: anywhere; --gap: clamp(20px, 2.15vw, 55px); --line: light-dark(#e6e6e6, var(--border)); }
.workflow > *, .workflow label, .workflow .spread > *, .workflow .button-row > * { min-width: 0; }
.workflow > [role=alert] { padding: var(--page-gutter); }
.workflow p, .workflow h2, .workflow h3 { margin: 0; }
.workflow :is(button,.button,input,select) { max-width: 100%; min-width: 0; }
.workflow :is(input,select) { padding-inline: clamp(10px, .78vw, 20px); }
.workflow .primary:not(:disabled) { background: light-dark(black,var(--text)); }
.workflow .spread { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.workflow .note { padding: clamp(16px,.94vw,24px); border-radius: 12px; }
.workflow .note p { margin-top: 10px; font-size: .94em; }
.workflow .danger { color: var(--error); background: var(--error-bg); }
.workflow .caution { color: light-dark(#a25616,var(--warning)); background: light-dark(#fff5e8,var(--warning-bg)); }
.workflow .info { color: light-dark(#305bc7,var(--brand)); background: light-dark(#eef3ff,var(--accent-bg)); }
.sheet { padding: clamp(24px,2.27vw,58px) var(--page-gutter) var(--page-gutter); }
.sheet h2 { font-size: clamp(22px,1.25vw,32px); color: var(--ink); line-height: 1.5; margin-bottom: clamp(16px,1.09vw,28px); }
.rail { display: flex; flex-direction: column; padding: var(--page-gutter) var(--gap); background: light-dark(#f6f8fb,var(--bg)); border-left: 1px solid var(--line); }
.rail h2 { color: var(--ink); font-size: clamp(21px,1.13vw,29px); line-height: 1.5; padding-bottom: clamp(18px,1.46vw,37.5px); border-bottom: 1px solid var(--line); margin-bottom: clamp(20px,1.76vw,45px); }
.rail :is(label,.detail) { font-size: clamp(15px,.704vw,18px); color: var(--muted); min-height: clamp(100px,5.78vw,148px); font-weight: 400; }
.rail b { font-size: clamp(17px,.86vw,22px); font-weight: 500; color: var(--text); display: block; margin-block: 14px; }
.rail :is(input,select,.button-row) { display: block; width: 100%; font-size: 1.11em; margin: 15px 0; min-height: clamp(44px,2.46vw,63px); }
.rail .button-row { display: flex; }
.rail .note { margin-top: auto; min-height: clamp(94px,5.93vw,152px); font-size: clamp(15px,.742vw,19px); }
.rail .actions { display: grid; grid-template-columns: minmax(0,295fr) minmax(0,380fr); gap: clamp(12px,.78vw,20px); margin-top: var(--gap); padding-top: var(--gap); border-top: 1px solid var(--line); }
.rail .actions > *, .filters > * { min-height: clamp(44px,2.42vw,62px); font-size: clamp(15px,.704vw,18px); }
.filters { display: grid; grid-template-columns: minmax(0,862fr) minmax(132px,211fr) minmax(114px,222fr); gap: clamp(12px,.9vw,23px); margin: clamp(22px,1.485vw,38px) 0 clamp(24px,1.68vw,43px); }
.filters input { font-size: 1em; }
.catalog { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: 16px 18px; }
.catalog button { display: grid; justify-content: start; gap: 9px; padding: clamp(12px,.74vw,19px); min-height: clamp(120px,6.094vw,156px); text-align: left; border-radius: 12px; font-size: clamp(15px,.665vw,17px); color: var(--muted); font-weight: 400; }
.catalog button[aria-pressed=true] { background: var(--accent-bg); border-color: var(--brand); color: var(--brand); }
.catalog strong { font-size: clamp(18px,.898vw,23px); color: var(--ink); }
.catalog small { color: var(--label); font-size: 1em; margin-top: 8px; }
.fields { display: grid; grid-template-columns: minmax(0,1fr); margin-top: clamp(36px,2.78vw,71px); gap: clamp(22px,2.11vw,54px); }
.fields select { display: block; width: 100%; font-size: 1.1em; margin: 1em 0 .45em; min-height: clamp(48px,3.046875vw,78px); font-weight: 400; }
.fields small { display: block; color: var(--muted); font-size: .85em; font-weight: 400; }
.fields .spread,.validate .sheet > .spread { padding-block: 14px; border-bottom: 1px solid var(--line); }
.validate .sheet { padding-top: clamp(24px,2.5vw,64px); }
.summary { padding: clamp(22px,1.41vw,36px) clamp(20px,1.484vw,38px); border-radius: 18px; min-height: clamp(168px,10.51vw,269px); }
.summary h2 { margin-block: clamp(16px,1.055vw,27px); }
.summary p { color: var(--label); }
.summary span,.record span { display: inline-grid; place-items: center; font-size: clamp(15px,.664vw,17px); font-weight: 500; width: min(100%,192px); min-height: 42px; border-radius: 8px; }
.validate h3 { margin: clamp(32px,3.125vw,80px) 0 clamp(24px,1.8vw,46px); font-size: clamp(19px,.976vw,25px); line-height: 1.5; }
.record { min-height: clamp(100px,5.47vw,140px); margin-bottom: 11px; }
.record b { font-size: 1.1em; font-weight: 500; }
.record p { color: var(--muted); font-size: .95em; margin-top: clamp(8px,.74vw,19px); }

/* 调试按草稿节点、变量和端口分栏，保持长变量名可读。 */
.debug { grid-template-columns: minmax(0,546fr) minmax(0,889fr) minmax(0,845fr); font-size: clamp(15px,.665vw,17px); }
.debug > aside { display: flex; flex-direction: column; background: var(--bg); }
.debug aside h2 { font-size: clamp(20px,.898vw,23px); line-height: 1.5; }
.trace-list { padding: clamp(24px,2.27vw,58px) clamp(16px,.898vw,23px) clamp(24px,4.25vw,109px); }
.trace-list > :is(h2,p) { margin-inline: clamp(4px,.94vw,24px); }
.trace-list h2 { margin-bottom: clamp(22px,2.8125vw,72px); }
.trace-list button { display: grid; grid-template-columns: auto minmax(0,1fr) auto; text-align: left; gap: clamp(10px,1.09vw,28px); padding: 12px clamp(8px,.94vw,24px); font-size: 1.06em; border: none; background: transparent; min-height: clamp(64px,3.67vw,94px); border-radius: 13px; margin-bottom: clamp(12px,1.76vw,45px); }
.trace-list button:is(:hover,[aria-pressed=true]) { background: var(--surface); }
.trace-list button b { display: grid; place-items: center; width: clamp(32px,1.64vw,42px); aspect-ratio: 1; background: var(--accent-bg); color: var(--brand); border-radius: 11px; }
.trace-list button small,.trace-list p { color: var(--muted); font-weight: 400; font-size: clamp(14px,.625vw,16px); }
.trace-list button[aria-pressed=true] small { color: var(--warning); }
.trace-list p:last-child { margin-top: auto; padding-top: 18px; }
.debug-main { padding: clamp(26px,3.48vw,89px) clamp(18px,4.41vw,113px) clamp(22px,2.5vw,64px) clamp(18px,3.44vw,88px); }
.debug-main h2 { font-size: clamp(21px,1.055vw,27px); }
.debug-main .pause { background: var(--warning-bg); color: var(--warning); min-width: min(100%,156px); border: 0; }
.debug-main h3 { margin: clamp(32px,3.594vw,92px) 0 clamp(24px,2.8125vw,72px); font-size: 1.12em; }
.debug-main dl { margin: 0 0 clamp(36px,2.89vw,74px); }
.debug-main dl div { min-height: clamp(70px,4.18vw,107px); border-top: 1px solid var(--line); padding: 14px; font-size: 1.06em; }
.debug-main dt { color: var(--muted); }
.debug-main dd { margin: 0; text-align: end; max-width: 65%; }
.debug .note { min-height: clamp(90px,4.61vw,118px); padding: 17px 22px; }
.debug-main .note { margin-bottom: clamp(20px,3.36vw,86px); }
.debug-main > .button { min-width: min(100%,281px); }
.debug-ports { padding: clamp(26px,2.89vw,74px) clamp(18px,2.383vw,61px) clamp(25px,3.2vw,82px) var(--gap); }
.debug-ports h2 { margin-bottom: clamp(28px,3.2vw,82px); }
.port { margin-bottom: clamp(20px,2.27vw,58px); }
.port span { display: block; color: var(--muted); font-size: .94em; margin-bottom: 16px; }
.port :is(button,div) { display: flex; align-items: center; justify-content: flex-start; min-height: clamp(42px,2.27vw,58px); width: 100%; padding: 10px 16px; background: var(--surface); border: 1px solid var(--line); border-radius: 10px; }
.port button:hover { border-color: var(--brand); }
.debug-ports .note { margin-top: auto; margin-bottom: clamp(22px,3.24vw,83px); }
.debug-ports .button { min-height: clamp(44px,2.11vw,54px); }
.canvas { grid-template-columns: minmax(0,1690fr) minmax(0,590fr); font-size: clamp(15px,.625vw,16px); }
.board { display: flex; flex-direction: column; min-width: 0; background: light-dark(#f6f7fa,var(--bg)); }
.tools { display: flex; flex-wrap: wrap; gap: clamp(8px,.704vw,18px); padding: clamp(22px,1.836vw,47px) clamp(16px,2.344vw,60px); }
.tools > * { width: clamp(104px,6.21vw,159px); min-height: clamp(42px,1.875vw,48px); text-align: center; }
.tools button:disabled { background: var(--surface); }
.tools select { padding-inline: 6px; }
.viewport { min-width: 0; overflow: auto; height: clamp(360px,55vh,766px); flex: 1 0 auto; }
.blank { display: grid; justify-items: center; align-content: center; min-height: 100%; text-align: center; padding: 20px; }
.blank strong { font-size: 1.3em; }
.blank p { color: var(--muted); margin: 12px 0 22px; }
.stage { position: relative; min-width: 100%; min-height: 100%; }
.stage svg { position: absolute; inset: 0; pointer-events: none; }
.stage path { fill: none; stroke: #98a8c6; stroke-width: 3; }
.step { display: grid; position: absolute; gap: 16px 20px; grid-template-columns: auto minmax(0, 1fr); border-radius: 18px;
  padding: 18px 20px; cursor: grab; touch-action: none; user-select: none; text-align: left; }
.step[aria-pressed=true] { z-index: 1; border-color: var(--brand); }
.step:active { cursor: grabbing; }
.step::before, .step::after { content: ''; position: absolute; top: calc(50% - 6px); width: 10px; height: 10px; border-radius: 50%;
  border: 1px solid var(--brand); background: var(--surface); }
.step::before { left: -6px; }
.step::after { right: -6px; }
.step span { font-size: 15px; color: var(--brand); }
.step strong, .step small { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: 21px; }
.step small { grid-column: 1 / -1; font-size: 17px; font-weight: 400; color: var(--muted); }

.workflow .result { margin: clamp(16px,2.77vw,71px) clamp(16px,3.28vw,84px) clamp(18px,3.28vw,84px) clamp(16px,2.77vw,71px); min-height: clamp(85px,4.61vw,118px); font-size: 1.18em; padding: 18px 26px; }
.result :is(button,.button) { font-size: .85em; min-width: min(100%,140px); }
.properties { display: grid; grid-template-columns: minmax(0,1fr); align-content: start; gap: clamp(20px,1.40625vw,36px); padding: clamp(20px,2.34vw,60px) var(--gap); }
.properties h2 { font-size: clamp(20px,1.016vw,26px); }
.properties > p { margin-top: -10px; font-size: 1.06em; margin-bottom: clamp(14px,1.48vw,38px); }
.properties label { color: var(--muted); }
.properties input,.properties select { display: block; width: 100%; margin-top: clamp(12px,.9vw,23px); min-height: clamp(46px,2.54vw,65px); }
.properties .remove { color: var(--error); }
.properties nav { margin-block: 14px; }
@media (max-width: 1799px) {
  .catalog { grid-template-columns: repeat(3,minmax(0,1fr)); }
  .canvas { grid-template-columns: minmax(0,1fr) minmax(325px,30%); }
  .debug { grid-template-columns: minmax(0,25fr) minmax(0,40fr) minmax(0,35fr); }
  .debug-main,.debug-ports { padding: 32px 24px; }
  .trace-list button { grid-template-columns: auto minmax(0,1fr); }
  .trace-list button small { grid-column: 2; }
  .record > div { flex-basis: 60%; }
  .record span { width: 28%; }
}
@media (max-width: 1199px) {
  .workflow { grid-template-columns: minmax(0,1fr); }
  .viewport { height: 45dvh; min-height: 240px; }
  .rail { border: 0; border-top: 1px solid var(--line); }
  .trace-list { display: grid !important; grid-template-columns: repeat(auto-fit,minmax(min(100%,218px),1fr)); gap: 10px; padding-block: 22px; }
  .trace-list > :is(h2,p) { grid-column: 1 / -1; margin-block: 0; }
  .trace-list button { margin-bottom: 0; }
}
@media (max-width: 767px) {
  .catalog { grid-template-columns: repeat(auto-fit,minmax(min(100%,142px),1fr)); gap: 12px; }
  .filters { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .filters input { grid-column: 1 / -1; }
  .record > div { flex-basis: 100%; }
  .record span { width: auto; padding-inline: 14px; }
  .debug-main,.debug-ports,.rail,.properties { padding: 22px 16px; }
  .tools > * { flex: 1 0 110px; }
  .rail .actions { grid-template-columns: minmax(0,1fr); }
  .debug-main dd { max-width: 100%; }
}
</style>
