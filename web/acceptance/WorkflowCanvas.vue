<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'

const emit = defineEmits<{ go: [id: string] }>()

// 画布只操作封闭的六节点样例。操作名称和条件均为显示文本，不解析表达式、不启动运行。
const steps = [
  { node: '4:2985', title: '读取资料', type: '知识检索', x: 48, y: 295 },
  { node: '4:2988', title: '提取事实', type: '事实提取', x: 456, y: 94 },
  { node: '4:2991', title: '检查质量', type: '质量检查', x: 456, y: 475 },
  { node: '4:2994', title: '依据完整？', type: '条件分支', x: 879, y: 295 },
  { node: '4:2997', title: '独立审核', type: '人工审核', x: 1280, y: 295 },
  { node: '4:3000', title: '退回补证', type: '人工确认', x: 1280, y: 585 },
]
const branch = 3
const review = 4
const revision = 5
const width = 1690
const height = 766
const cardWidth = 272
const cardHeight = 140
type Point = { x: number; y: number }
const required = [
  { from: 0, to: 1 }, { from: 0, to: 2 }, { from: 1, to: branch },
  { from: 2, to: branch }, { from: branch, to: review }, { from: branch, to: revision },
]
const inputs = [
  ['项目资料', '设备运行记录'], ['读取资料 · 原文片段', '读取资料 · 来源清单'],
  ['读取资料 · 来源清单', '读取资料 · 原文片段'], ['提取事实 · facts', '检查质量 · 依据完整性', '提取事实 · 依据完整性'],
  ['依据完整？ · 已核对材料', '提取事实 · 事实候选'], ['依据完整？ · 缺失项', '检查质量 · 问题清单'],
]
const initialPositions = () => steps.map(({ x, y }) => ({ x, y }))
const diagram = ref({
  positions: initialPositions(),
  edges: required.slice(),
  variables: inputs.map((options, i) => i === branch ? '' : options[0]),
  rule: '等于 true',
  yes: review,
})
type Diagram = typeof diagram.value
const selected = ref(branch)
const current = computed(() => steps[selected.value])
const undoStack = ref<Diagram[]>([])
const redoStack = ref<Diagram[]>([])
const notice = ref('')
const viewport = ref<HTMLElement>()
const inputVariable = ref<HTMLSelectElement>()
const naturalScale = ref(1)
const zoom = ref<number>()
const scale = computed(() => zoom.value ?? naturalScale.value)
const connecting = ref<number | null>(null)
const endpoint = ref<Point>()
const gesture = shallowRef<{
  source: number; start: Point; before: Diagram; kind: 'wire' | 'move'; pointer: number
}>()
const missingEdge = computed(() => required.find(pair =>
  !diagram.value.edges.some(edge => edge.from === pair.from && edge.to === pair.to)))
const needsVariable = computed(() => !missingEdge.value && !diagram.value.variables[branch])
const issue = computed(() => {
  const missing = missingEdge.value
  if (missing) return '请连接「' + steps[missing.from].title + '」到「' + steps[missing.to].title + '」。'
  if (needsVariable.value) return '请把「提取事实」的 facts 连接到条件节点，校验通过后再提交审核。'
  return ''
})

let resize: ResizeObserver | undefined
onMounted(() => {
  resize = new ResizeObserver(([entry]) => {
    naturalScale.value = Math.max(0.7, Math.min(1, entry.contentRect.width / width))
  })
  if (viewport.value) resize.observe(viewport.value)
})
onBeforeUnmount(() => resize?.disconnect())

// 一个手势只保存一个快照。位置和连接一起回退，属性调整也进入同一撤销历史。
function snapshot(): Diagram {
  return JSON.parse(JSON.stringify(diagram.value))
}
function record(previous: Diagram) {
  if (JSON.stringify(previous) === JSON.stringify(diagram.value)) return
  undoStack.value.push(previous)
  if (undoStack.value.length > 80) undoStack.value.shift()
  redoStack.value = []
  notice.value = ''
}
function restore(from: Diagram[], to: Diagram[]) {
  const previous = from.pop()
  if (!previous) return
  cancel()
  to.push(snapshot())
  diagram.value = previous
}
function arrange() {
  const previous = snapshot()
  diagram.value.positions = initialPositions()
  record(previous)
  zoom.value = undefined
  viewport.value?.scrollTo(0, 0)
}
function change(field: 'variable' | 'rule' | 'yes' | 'no', event: Event) {
  const value = (event.target as HTMLSelectElement).value
  const previous = snapshot()
  if (field === 'variable') diagram.value.variables[selected.value] = value
  else if (field === 'rule') diagram.value.rule = value
  else diagram.value.yes = (field === 'yes') === (Number(value) === review) ? review : revision
  record(previous)
}
function proceed(target?: string) {
  if (issue.value) {
    notice.value = ''
    selected.value = branch
    viewport.value?.closest('.wf')?.querySelector<HTMLElement>('.wf-result')?.focus()
  } else if (target) emit('go', target)
  else notice.value = '已在当前验收画布保存映射，离开后重置。'
}
async function locateVariable() {
  selected.value = branch
  await nextTick()
  inputVariable.value?.focus()
}
function port(index: number, output: boolean): Point {
  const pos = diagram.value.positions[index]
  return { x: pos.x + (output ? cardWidth : 0), y: pos.y + cardHeight / 2 }
}
function curve(index: number, end: Point) {
  const start = port(index, true)
  const control = Math.max(50, (end.x - start.x) / 2)
  return 'M' + start.x + ' ' + start.y + ' C' + (start.x + control) + ' ' + start.y +
    ' ' + (end.x - control) + ' ' + end.y + ' ' + end.x + ' ' + end.y
}
function cancel() {
  if (gesture.value?.kind === 'move') diagram.value = gesture.value.before
  gesture.value = undefined
  connecting.value = null
  endpoint.value = undefined
  notice.value = ''
}
function beginWire(i: number) {
  selected.value = i
  connecting.value = i
  notice.value = '从「' + steps[i].title + '」连接到目标节点的左侧端口。按 Esc 取消。'
}
function connect(to: number) {
  const from = connecting.value
  cancel()
  if (from === null) { selected.value = to; return }
  const pair = required.find(edge => edge.from === from && edge.to === to)
  if (!pair) { notice.value = '两个端口不匹配，请沿样例的并行、汇合与审核路径连接。'; return }
  if (diagram.value.edges.some(edge => edge.from === from && edge.to === to)) {
    notice.value = '端口已连接。选择连线可以断开，再重新连接。'
    return
  }
  const previous = snapshot()
  diagram.value.edges.push(pair)
  record(previous)
}
function disconnect(i: number) {
  const previous = snapshot()
  diagram.value.edges.splice(i, 1)
  record(previous)
}
function move(i: number, pos: Point) {
  diagram.value.positions[i] = {
    x: Math.round(Math.min(width - cardWidth - 16, Math.max(16, pos.x))),
    y: Math.round(Math.min(height - cardHeight - 16, Math.max(16, pos.y))),
  }
}
function nudge(event: KeyboardEvent, i: number) {
  const direction: Record<string, number[]> = {
    ArrowUp: [0, -8], ArrowDown: [0, 8], ArrowLeft: [-8, 0], ArrowRight: [8, 0],
  }
  const delta = direction[event.key]
  if (!delta) return
  event.preventDefault()
  selected.value = i
  const previous = snapshot()
  const pos = previous.positions[i]
  move(i, { x: pos.x + delta[0], y: pos.y + delta[1] })
  record(previous)
}
function start(event: PointerEvent, i: number, kind: 'wire' | 'move') {
  if (event.button !== 0 || gesture.value) return
  cancel()
  if (kind === 'wire') beginWire(i)
  else selected.value = i
  const handle = event.currentTarget as HTMLElement
  handle.setPointerCapture(event.pointerId)
  gesture.value = { source: i, kind, before: snapshot(), start: { x: event.clientX, y: event.clientY }, pointer: event.pointerId }
}
function drag(event: PointerEvent) {
  const action = gesture.value
  if (!action || action.pointer !== event.pointerId) return
  const dx = (event.clientX - action.start.x) / scale.value
  const dy = (event.clientY - action.start.y) / scale.value
  const origin = action.before.positions[action.source]
  if (action.kind === 'move') move(action.source, { x: origin.x + dx, y: origin.y + dy })
  else endpoint.value = { x: origin.x + cardWidth + dx, y: origin.y + cardHeight / 2 + dy }
}
function finish(event: PointerEvent) {
  const action = gesture.value
  if (!action || action.pointer !== event.pointerId) return
  gesture.value = undefined
  endpoint.value = undefined
  if (action.kind === 'move') record(action.before)
  else {
    const target = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>('[data-inlet]')
    if (target) connect(Number(target.dataset.inlet))
  }
}
</script>

<template>
  <section class="wf" aria-label="工作流节点画布" @keydown.esc="cancel">
    <header class="wf-header">
      <button class="wf-back" @click="emit('go', 'B14.01')">‹　 工作流中心　 /　 工厂诊断流程</button>
      <span class="wf-version">草稿 12</span>
      <div class="wf-actions">
        <button data-design-id="4:2974" data-design-rect="1840,53,148,48"
          @click="notice = '草稿仅保留在当前验收画布，离开后重置。'">保存</button>
        <button data-design-id="4:2975" data-design-rect="2009,53,148,48" @click="proceed('B14.07')">校验</button>
        <button data-design-id="4:2976" data-design-rect="2178,53,148,48" @click="emit('go', 'B14.06')">隔离调试</button>
        <button data-design-id="4:2977" data-design-rect="2347,53,148,48" class="wf-black" :disabled="!!issue" @click="proceed('B14.08')">提交审核</button>
      </div>
    </header>
    <div class="wf-body">
      <div class="wf-board">
        <div class="wf-tools">
          <button data-design-id="4:2979" data-design-rect="340,185,159,48" @click="emit('go', 'B14.04')">＋ 注册节点</button>
          <button :disabled="!undoStack.length" @click="restore(undoStack, redoStack)">撤销</button>
          <button :disabled="!redoStack.length" @click="restore(redoStack, undoStack)">重做</button>
          <button @click="arrange">自动布局</button>
          <select v-model="zoom" aria-label="画布缩放">
            <option :value="undefined">缩放　{{ Math.round(naturalScale * 100) }}%</option>
            <option v-for="value in [0.5, 0.75, 1, 1.25, 1.5, 2]" :key="value" :value="value">缩放　{{ value * 100 }}%</option>
          </select>
        </div>
        <div ref="viewport" class="wf-viewport" tabindex="0" aria-label="拖动或使用方向键移动节点，选择连线可断开">
          <div :style="{ width: width * scale + 'px', height: height * scale + 'px', overflow: 'hidden' }">
            <div class="wf-stage" :style="{ width: width + 'px', height: height + 'px', transform: 'scale(' + scale + ')' }"
              @pointermove="drag" @pointerup="finish" @pointercancel="cancel">
              <svg width="100%" height="100%" aria-label="节点连接">
                <g v-for="(edge, i) in diagram.edges" :key="edge.from + '-' + edge.to"
                  role="button" tabindex="0" :aria-label="'断开' + steps[edge.from].title + '到' + steps[edge.to].title"
                  @click="disconnect(i)" @keydown.enter.prevent="disconnect(i)" @keydown.space.prevent="disconnect(i)">
                  <path class="wf-hit" :d="curve(edge.from, port(edge.to, false))" />
                  <path :d="curve(edge.from, port(edge.to, false))" />
                  <text v-if="edge.from === branch" :x="port(edge.from,true).x + 62"
                    :y="port(edge.from,true).y + (edge.to === review ? -18 : 100)">{{ edge.to === diagram.yes ? '是' : '否' }}</text>
                </g>
                <path v-if="connecting !== null && endpoint" class="wf-preview" :d="curve(connecting, endpoint)" />
              </svg>
              <div v-for="(step,i) in steps" :key="step.node" class="wf-step"
                :style="{ left: diagram.positions[i].x + 'px', top: diagram.positions[i].y + 'px' }">
                <button class="wf-node" :aria-pressed="selected === i" :data-design-id="step.node"
                  :data-design-rect="[step.x + 280,step.y + 300,cardWidth,cardHeight].join(',')"
                  @pointerdown="start($event,i,'move')" @click="selected=i" @keydown="nudge($event,i)">
                  <span>节点 0{{ i+1 }}　/　{{ step.type }}</span>
                  <strong>{{ step.title }}</strong>
                </button>
                <button class="wf-port wf-in" :data-inlet="i" :aria-label="step.title + '输入端口'" @click="connect(i)"></button>
                <button class="wf-port wf-out" :aria-label="step.title + '输出端口'" :aria-pressed="connecting === i"
                  @pointerdown="start($event,i,'wire')" @click="!$event.detail && beginWire(i)"></button>
              </div>
            </div>
          </div>
        </div>
        <div tabindex="-1" class="wf-result" :class="{ invalid: issue && !notice }" role="status">
          <div>
            <strong>{{ notice ? '画布提示' : needsVariable ? '节点 04 缺少输入变量' : issue ? '校验失败' : '校验通过' }}</strong>
            <div>{{ notice || issue || '节点连接和输入变量均已填写。当前为隔离验收样例。' }}</div>
          </div>
          <button v-if="needsVariable && !notice" type="button" @click="locateVariable">定位节点</button>
        </div>
      </div>
      <form class="wf-side" @submit.prevent="proceed()">
        <h2>{{ current.type }}</h2>
        <p>节点 0{{ selected + 1 }}　/　{{ current.title }}</p>
        <label>输入变量　·　必填
          <select ref="inputVariable" :value="diagram.variables[selected]" data-design-id="4:3009" data-design-rect="2024,404,470,65"
            :aria-invalid="!diagram.variables[selected]" @change="change('variable',$event)">
            <option value="">请选择输入变量</option>
            <option v-for="option in inputs[selected]" :key="option">{{ option }}</option>
          </select>
        </label>
        <template v-if="selected === branch">
          <label>判断条件
            <select :value="diagram.rule" data-design-id="4:3011" data-design-rect="2024,553,470,65" @change="change('rule',$event)">
              <option>等于 true</option><option>等于 false</option>
            </select>
          </label>
          <label v-for="key in (['yes','no'] as const)" :key="key">{{ key === 'yes' ? '条件成立' : '条件不成立' }}
            <select :value="key === 'yes' ? diagram.yes : diagram.yes === review ? revision : review"
              :data-design-id="key === 'yes' ? '4:3013' : '4:3015'"
              :data-design-rect="key === 'yes' ? '2024,702,470,65' : '2024,851,470,65'" @change="change(key,$event)">
              <option v-for="index in [review,revision]" :key="index" :value="index">{{ steps[index].title }}</option>
            </select>
          </label>
        </template>
        <p class="wf-warning">审核节点为必经步骤，无法移除。</p>
        <button v-if="selected !== branch" type="button" @click="emit('go', 'B14.05')">变量映射</button>
        <button type="submit" class="wf-black" data-design-id="4:3017" data-design-rect="2024,1180,470,56">保存映射</button>
      </form>
    </div>
  </section>
</template>

<style scoped>
.wf { container-type: inline-size; min-width: 0; width: 100%; color: #111; font: 16px/1.5 "Noto Sans SC", "Microsoft YaHei", sans-serif; background: #fff; }
.wf, .wf * { box-sizing: border-box; }
.wf :is(button, select) { min-width: 0; min-height: 0; font: inherit; height: 48px; border-radius: 10px; padding: 0 12px; border: 1px solid #d3d9e1; background: #fff; color: #111; cursor: pointer; }
.wf button:hover:not(:disabled) { border-color: #2063b3; }
.wf button:disabled { cursor: not-allowed; color: #717986; }
.wf :focus-visible { outline: 3px solid #2063b3; outline-offset: 2px; }
.wf .wf-black { color: #fff; background: #000; border: 0; }
.wf .wf-black:hover:not(:disabled) { background: #253143; }
.wf-header, .wf-actions, .wf-tools { display: flex; flex-wrap: wrap; align-items: center; }
.wf-header { gap: 21px; min-height: 108px; padding: 23px 65px 37px 50px; }
.wf .wf-back { font-size: 21px; font-weight: 600; text-align: left; padding: 0; border: 0; width: 424px; justify-content: flex-start; height: auto; }
.wf-version { display: grid; place-items: center; background: #f7f7f7; color: #636d7b; height: 40px; width: 124px; border-radius: 8px; }
.wf-actions { margin-left: auto; gap: 21px; }
.wf-actions button { width: 148px; }
.wf-body { display: grid; grid-template-columns: minmax(0,1fr) clamp(340px,25.878cqw,590px); }
.wf-board { position: relative; background: #f7f7f7; min-width: 0; display: flex; flex-direction: column; }
.wf-tools { gap: 18px; padding: 47px 60px 67px; }
.wf-tools :is(button,select) { width: 159px; text-align: center; }
.wf-viewport { min-width: 0; max-width: 100%; overflow: auto; }
.wf-stage { position: relative; transform-origin: 0 0; }
.wf-stage svg { position: absolute; inset: 0; overflow: visible; }
.wf-stage path { fill: none; stroke: #8193ae; stroke-width: 3; }
.wf-stage .wf-hit { stroke-width: 20; stroke: transparent; }
.wf-stage g { cursor: pointer; }
.wf-stage g:is(:hover,:focus) path:last-of-type { stroke: #ba3734; }
.wf-stage .wf-preview { stroke: #2063b3; stroke-dasharray: 8 5; pointer-events: none; }
.wf-step { position: absolute; width: 272px; height: 140px; }
.wf .wf-node { width: 100%; height: 100%; display: grid; justify-items: start; justify-content: stretch; align-content: center; gap: 12px; padding: 0 26px; border-radius: 14px; cursor: grab; user-select: none; touch-action: none; }
.wf-node span { color: #636d7b; }
.wf-node strong { font-size: 22px; }
.wf .wf-node:active { cursor: grabbing; }
.wf .wf-node[aria-pressed=true] { background: #ecf3ff; border: 2px solid #2063b3; }
.wf .wf-port { position: absolute; top: 54px; padding: 8px; width: 32px; height: 32px; border: 0; background: transparent; touch-action: none; }
.wf-port::after { content: ''; display: block; width: 16px; height: 16px; background: #fff; border-radius: 50%; border: 3px solid #2063b3; box-sizing: border-box; }
.wf-in { left: -16px; }
.wf-out { right: -16px; }
.wf-port:hover::after, .wf-port[aria-pressed=true]::after { background: #2063b3; }
.wf-result { padding: 22px 32px; min-height: 118px; margin: auto 84px 84px 71px; border-radius: 12px; color: #2063b3; background: #ecf3ff; }
.wf-result.invalid { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; background: #fdeceb; color: #ba3734; }
.wf-result button { width: 140px; }
.wf-result strong { display: block; font-size: 20px; margin-bottom: 10px; }
.wf-side { padding: 60px clamp(24px,2.895cqw,66px) 156px clamp(24px,2.369cqw,54px); min-width: 0; display: flex; flex-direction: column; min-height: 1254px; }
.wf-side h2 { margin: 0 0 22px; font-size: 26px; line-height: 39px; }
.wf-side p { margin: 0 0 72px; font-size: 17px; line-height: 26px; color: #636d7b; }
.wf-side label { display: block; height: 149px; font-size: 16px; line-height: 24px; font-weight: 500; }
.wf-side select { display: block; height: 65px; width: 100%; margin-top: 23px; padding-inline: 18px; font-weight: 400; font-size: 18px; }
.wf-side select[aria-invalid=true] { border-color: #ba3734; color: #ba3734; }
.wf-side .wf-warning { margin: 67px 0 24px; color: #a84f15; }
.wf-side button { width: 100%; height: 56px; margin-top: auto; font-size: 18px; }
@container (max-width: 2100px) {
  .wf-header { padding: 20px 28px; min-height: 88px; }
  .wf .wf-back { width: auto; font-size: 18px; }
  .wf-actions, .wf-tools { gap: 10px; }
  .wf-actions button { width: 108px; }
  .wf-tools { padding: 24px; }
  .wf-tools :is(button,select) { width: 130px; }
  .wf-side { min-height: 0; padding: 30px 24px; }
  .wf-side h2 { margin-bottom: 8px; }
  .wf-side p, .wf-side .wf-warning { margin: 0 0 24px; }
  .wf-side label { height: 108px; }
  .wf-side select { height: 52px; margin-top: 8px; }
  .wf-result { margin: auto 24px 24px; padding: 18px; min-height: 0; }
}
@container (max-width: 1020px) {
  .wf-header { gap: 12px; }
  .wf-actions { margin-left: 0; }
  .wf-body { grid-template-columns: minmax(0,1fr); }
  .wf-header, .wf-side, .wf-tools { padding: 18px 16px; }
  .wf-result { margin: 16px; }
  .wf-tools :is(button,select), .wf-actions button { width: auto; }
  .wf-viewport { max-height: 60dvh; }
}
</style>
