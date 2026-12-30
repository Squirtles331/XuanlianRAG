<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { decodeFile } from './model'

// PDF.js 由同源 Java WebJar 提供。只暴露本页实际需要的只读接口。
interface Viewport { width: number; height: number }
interface Rendering { promise: Promise<void>; cancel(): void }
interface PdfPage {
  getViewport(options: { scale: number }): Viewport
  render(options: { canvas: HTMLCanvasElement; viewport: Viewport; annotationMode: 0 }): Rendering
  cleanup(): void
}
interface PdfDocument { numPages: number; getPage(index: number): Promise<PdfPage> }
interface PdfJob { promise: Promise<PdfDocument>; destroy(): Promise<void> }
interface PdfLibrary { GlobalWorkerOptions: { workerSrc: string }; getDocument(options: Record<string, unknown>): PdfJob }

const props = defineProps<{ content: string }>()
const canvas = ref<HTMLCanvasElement>()
const current = ref(0)
const count = ref(0)
const status = ref('正在读取 PDF…')
const busy = ref(true)
const failed = ref(false)
let closed = false
let job: PdfJob | undefined
let doc: PdfDocument | undefined
let rendering: Rendering | undefined
let timeout: ReturnType<typeof setTimeout>

function stop() {
  if (closed) return
  closed = true
  clearTimeout(timeout)
  rendering?.cancel()
  void job?.destroy().catch(() => undefined)
  if (canvas.value) canvas.value.width = canvas.value.height = 0
}
onBeforeUnmount(stop)
function fail() {
  if (closed) return
  failed.value = true
  stop()
}

async function draw(index: number) {
  if (closed || !doc || !canvas.value || index < 1 || index > count.value) return
  busy.value = true
  status.value = '正在绘制第 ' + index + ' 页…'
  clearTimeout(timeout)
  timeout = setTimeout(fail, 12000)
  try {
    const page = await doc.getPage(index)
    if (closed) return
    const size = page.getViewport({ scale: 1 })
    const viewport = page.getViewport({ scale: Math.min(2, 1300 / size.width, 1600 / size.height) })
    if (!(viewport.width >= 1 && viewport.width <= 1301 && viewport.height >= 1 && viewport.height <= 1601)) return fail()
    canvas.value.width = Math.ceil(viewport.width)
    canvas.value.height = Math.ceil(viewport.height)
    rendering = page.render({ canvas: canvas.value, viewport, annotationMode: 0 })
    await rendering.promise
    if (closed) return
    rendering = undefined
    page.cleanup()
    clearTimeout(timeout)
    current.value = index
    status.value = '第 ' + index + ' / ' + count.value + ' 页'
    busy.value = false
  } catch {
    fail()
  }
}

onMounted(async () => {
  timeout = setTimeout(fail, 12000)
  try {
    const libraryPath = '/admin/pdf.mjs'
    const lib: PdfLibrary = await import(/* @vite-ignore */ libraryPath)
    if (closed) return
    lib.GlobalWorkerOptions.workerSrc = '/admin/pdf.worker.mjs'
    // 数据来自权限校验后的内容接口。禁止加载远程文档、XFA 表单、字体与插件。
    job = lib.getDocument({
      data: decodeFile(props.content), stopAtErrors: true, verbosity: 0, enableXfa: false, useWorkerFetch: false,
      disableFontFace: true, useSystemFonts: true, useWasm: false, disableWorkerRendering: true,
      maxImageSize: 4194304, canvasMaxAreaInBytes: 16777216,
    })
    doc = await job.promise
    if (closed) return
    if (doc.numPages < 1 || doc.numPages > 50) return fail()
    count.value = doc.numPages
    await draw(1)
  } catch {
    fail()
  }
})
</script>

<template>
  <a-alert v-if="failed" type="warning">无法预览此 PDF，请下载原件。</a-alert>
  <template v-else>
    <div class="toolbar controls">
      <a-button :disabled="busy || current <= 1" @click="draw(current - 1)">上一页</a-button>
      <span role="status">{{ status }}</span>
      <a-button :disabled="busy || current >= count" @click="draw(current + 1)">下一页</a-button>
    </div>
    <canvas ref="canvas" :hidden="busy" :aria-label="status" />
    <span class="muted">本机只读预览，最多 50 页。字体、图像和批注可能与原件有差异。</span>
  </template>
</template>

<style scoped>
.controls { justify-content: center; }
canvas { align-self: center; max-width: 100%; max-height: 55vh; object-fit: contain; }
</style>
