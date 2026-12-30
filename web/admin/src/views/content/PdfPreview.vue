<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { decodeFile } from './model'

// 只声明当前页面实际使用的 PDF.js 接口，模块和解析线程由 Java 从同一版本的 WebJar 提供。
interface Render { promise: Promise<void>; cancel(): void }
interface PdfPage {
  getViewport(options: {scale: number}): {width: number; height: number}
  render(options: {canvas: HTMLCanvasElement; viewport: unknown; annotationMode: number}): Render
  cleanup(): void
}
interface Pdf { numPages: number; getPage(index: number): Promise<PdfPage> }
interface Job { promise: Promise<Pdf>; destroy(): Promise<void> }
interface PdfLibrary {
  GlobalWorkerOptions: { workerSrc: string }
  getDocument(options: Record<string, unknown>): Job
}

const props = defineProps<{ content: string }>()
const canvas = ref<HTMLCanvasElement>()
const current = ref(0)
const total = ref(0)
const waiting = ref(true)
const failed = ref(false)
const status = computed(() => waiting.value ? '正在绘制 PDF…' : '第 ' + current.value + ' / ' + total.value + ' 页')
let job: Job | undefined
let pdf: Pdf | undefined
let render: Render | undefined
let closed = false
let timer: number

function stop() {
  if (closed) return
  closed = true
  window.clearTimeout(timer)
  render?.cancel()
  void job?.destroy().catch(() => undefined)
  if (canvas.value) canvas.value.width = canvas.value.height = 0
}
function fail() {
  failed.value = true
  stop()
}
async function draw(index: number) {
  const node = canvas.value
  if (!node || closed || !pdf || render || index < 1 || index > total.value) return
  waiting.value = true
  window.clearTimeout(timer)
  timer = window.setTimeout(fail, 12000)
  try {
    const page = await pdf.getPage(index)
    if (closed) return
    const size = page.getViewport({ scale: 1 })
    const viewport = page.getViewport({ scale: Math.min(2, 1300 / size.width, 1600 / size.height) })
    if (!(viewport.width >= 1 && viewport.width <= 1301 && viewport.height >= 1 && viewport.height <= 1601)) return fail()
    node.width = Math.ceil(viewport.width)
    node.height = Math.ceil(viewport.height)
    render = page.render({ canvas: node, viewport, annotationMode: 0 })
    await render.promise
    if (closed) return
    render = undefined
    page.cleanup()
    window.clearTimeout(timer)
    current.value = index
    waiting.value = false
  } catch {
    fail()
  }
}

onBeforeUnmount(stop)
onMounted(async () => {
  timer = window.setTimeout(fail, 12000)
  try {
    const path = '/admin/pdf.mjs'
    const lib: PdfLibrary = await import(/* @vite-ignore */ path)
    if (closed) return
    lib.GlobalWorkerOptions.workerSrc = '/admin/pdf.worker.mjs'
    job = lib.getDocument({
      data: decodeFile(props.content), stopAtErrors: true, verbosity: 0, enableXfa: false, useWorkerFetch: false,
      disableFontFace: true, useSystemFonts: true, useWasm: false, disableWorkerRendering: true,
      maxImageSize: 4194304, canvasMaxAreaInBytes: 16777216,
    })
    pdf = await job.promise
    if (closed) return
    total.value = pdf.numPages
    if (total.value < 1 || total.value > 50) return fail()
    await draw(1)
  } catch {
    fail()
  }
})
</script>

<template>
  <a-alert v-if="failed" type="warning">无法预览此 PDF，请下载原件。</a-alert>
  <template v-else>
    <nav aria-label="PDF 翻页" class="pdf-controls">
      <a-button :disabled="waiting || current === 1" @click="draw(current - 1)">上一页</a-button>
      <span role="status">{{ status }}</span>
      <a-button :disabled="waiting || current === total" @click="draw(current + 1)">下一页</a-button>
    </nav>
    <div class="pdf-page"><canvas v-show="!waiting" ref="canvas" :aria-label="status" /></div>
    <span class="muted">本机只读预览，最多 50 页。字体、图像和批注可能与原件有差异。</span>
  </template>
</template>

<style scoped>
.pdf-controls { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.pdf-page { max-height: 55vh; overflow: auto; }
.pdf-page canvas { display: block; max-width: 100%; margin: 0 auto; }
</style>
