/**
 * 知库助手 V3.0 画框核对。在 web/frontend/ 下启动隔离验收入口后，执行
 * node qa/visual.mjs 或 node qa/visual.mjs B02.04 B04.01。
 * 只读取本机验收应用。基准图缺失时仍采集浏览器证据，绝不用本次截图补作基准。
 */
import { chromium } from '@playwright/test'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { appendFile, mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { availableParallelism } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const web = fileURLToPath(new URL('../', import.meta.url))
const origin = 'http://127.0.0.1:5174'
const desktop = { width: 2560, height: 1392, name: 'design' }
const widths = [
  [1920, 1080], [1440, 900], [1200, 820], [1199, 820], [768, 1024], [375, 812], [320, 640],
].map(([width, height]) => ({ width, height, name: String(width) }))
// 双倍 DPR 配合一半的 CSS 视口模拟 200% 重排。与用户在浏览器中实际设置缩放分开登记。
const zoom = { width: 1280, height: 696, name: 'zoom-200-simulated' }
const tolerance = 4
const digest = data => createHash('sha256').update(data).digest('hex')

// 此函数在 Chromium 中执行。记录真实位置和逐项偏差，保留每个超限控件的设计节点 ID。
export function measure({ id, baseline, tolerance }) {
  const root = document.querySelector('[data-screen-id="' + id + '"]')
  const errors = []
  const controls = []
  const navigation = []
  if (!root?.querySelector('main,.workflow-host') || root.querySelector('.missing') || !root.innerText.trim()) errors.push('empty-screen')
  if (location.hash !== '#/' + id) errors.push('wrong-hash')
  const doc = document.scrollingElement ?? document.documentElement
  const overflow = Math.max(0, doc.scrollWidth - doc.clientWidth)
  if (overflow > 1) errors.push('horizontal-overflow')
  const visible = element => element.checkVisibility({ visibilityProperty: true, opacityProperty: true })
  const unavailable = [...document.images].filter(img => visible(img) && !img.naturalWidth).length
  if (unavailable) errors.push('missing-image')
  const clipped = []
  for (const el of document.querySelectorAll('button, a[href], input, select, textarea, [role="button"]')) {
    if (!visible(el) || el.closest('[inert],[aria-hidden="true"]')) continue
    const box = el.getBoundingClientRect()
    if (box.width <= 1 || box.height <= 1 || (box.left >= -1 && box.right <= doc.clientWidth + 1)) continue
    // 表格、画布等局部滚动区域允许比视口宽，外部主体仍需完整可达。
    let scrollable = false
    for (let parent = el.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
      if (['auto', 'scroll'].includes(getComputedStyle(parent).overflowX) && parent.scrollWidth > parent.clientWidth) {
        scrollable = true
        break
      }
    }
    if (!scrollable) clipped.push(el.dataset.designId ?? (el.tagName + '.' + el.className))
  }
  if (clipped.length) errors.push('offscreen-controls')
  if (baseline) {
    // 普通项目导航由多页共享。只保存实际 DOM 位置，独立交给 check-layers 与 Ardot 主组件对照。
    for (const el of root?.querySelectorAll('.domains [data-ardot-node]') ?? []) {
      if (!visible(el)) continue
      const rect=el.getBoundingClientRect()
      navigation.push([el.dataset.ardotNode, rect.x, rect.y, rect.width, rect.height])
    }
    for (const el of document.querySelectorAll('[data-design-rect]')) {
      if (!visible(el)) continue
      const node = el.dataset.designId
      const parts = el.dataset.designRect.split(',')
      const expected = parts.map(Number)
      if (!node || parts.length !== 4 || parts.some(p => !p.trim()) || !expected.every(Number.isFinite)) {
        errors.push('invalid-marker')
        continue
      }
      const box = el.getBoundingClientRect()
      const actual = [box.left + scrollX, box.top + scrollY, box.width, box.height]
      const delta = Math.max(...actual.map((value, i) => Math.abs(value - expected[i])))
      controls.push({ node, expected, actual, delta })
    }
    if (controls.some(c => c.delta > tolerance)) errors.push('control-geometry')
  }
  return { coverage: root?.dataset.reference, overflow, clipped, unavailable, controls, navigation, errors }
}

// 在独立的空白页使用浏览器 PNG 解码器。尺寸不一致时不做拉伸或裁切。
export async function comparePixels([reference, actual]) {
  const [before, after] = await Promise.all([reference, actual].map(async data => {
    const bytes = Uint8Array.from(atob(data), char => char.charCodeAt(0))
    return createImageBitmap(new Blob([bytes], { type: 'image/png' }))
  }))
  try {
    const { width, height } = before
    if (width !== after.width || height !== after.height) {
      return { status: 'SIZE_MISMATCH', reference: [width, height], actual: [after.width, after.height] }
    }
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d', { willReadFrequently: true })
    const pixels = image => {
      ctx.clearRect(0, 0, width, height)
      ctx.drawImage(image, 0, 0)
      return ctx.getImageData(0, 0, width, height)
    }
    const diff = pixels(before)
    const other = pixels(after).data
    let changed = 0
    let maxDelta = 0
    let sum = 0
    for (let i = 0; i < other.length; i += 4) {
      let delta = 0
      for (let offset = i; offset < i + 4; offset++) {
        const channel = Math.abs(diff.data[offset] - other[offset])
        sum += channel
        delta = Math.max(delta, channel)
      }
      if (delta) changed++
      maxDelta = Math.max(maxDelta, delta)
      diff.data[i] = delta
      diff.data[i + 1] = diff.data[i + 2] = 0
      diff.data[i + 3] = 255
    }
    const count = width * height
    const stats = { status: 'COMPARED', count, changed, ratio: changed / count, maxDelta, meanRgbaDelta: sum / other.length }
    if (changed) {
      ctx.putImageData(diff, 0, 0)
      stats.image = canvas.toDataURL().split(',')[1]
    }
    return stats
  } finally {
    before.close()
    after.close()
  }
}

async function compare(blank, id, png, output) {
  let reference
  try {
    reference = await readFile(join(web, 'target', 'v3-reference', id + '.png'))
  } catch (error) {
    if (error.code === 'ENOENT') return { status: 'NO_REFERENCE' }
    throw error
  }
  const { image, ...result } = await blank.evaluate(comparePixels, [reference, png].map(b => b.toString('base64')))
  if (image) {
    result.diff = id + '-diff.png'
    await writeFile(join(output, result.diff), Buffer.from(image, 'base64'))
  }
  return { ...result, referenceSha256: digest(reference) }
}

async function inspect(page, blank, screen, viewport, output, problems) {
  const { id, nodeId } = screen
  const { width, height, name } = viewport
  const baseline = name === 'design'
  const entry = { id, nodeId, viewport: name, errors: [] }
  try {
    const size = page.viewportSize()
    if (size.width !== width || size.height !== height) await page.setViewportSize({ width, height })
    if (page.url().startsWith(origin + '/#/')) {
      await page.evaluate(value => { location.hash = '/' + value }, id)
    } else await page.goto(origin + '/#/' + id, { waitUntil: 'domcontentloaded' })
    await page.locator('[data-screen-id="' + id + '"]').waitFor({ state: 'visible' })
    await page.evaluate(async () => {
      scrollTo(0, 0)
      await document.fonts.ready
      await Promise.all([...document.images].map(img => img.decode().catch(() => null)))
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
    })
    Object.assign(entry, await page.evaluate(measure, { id, baseline, tolerance }))
    if (baseline || entry.errors.length || problems.length) {
      entry.screenshot = id + '-' + name + '.png'
      const png = await page.screenshot({
        path: join(output, entry.screenshot), animations: 'disabled', caret: 'hide', scale: 'device',
      })
      entry.sha256 = digest(png)
      if (baseline) entry.pixels = await compare(blank, id, png, output)
    }
  } catch (error) {
    // 禁止写入任意页面错误消息、URL 参数、请求头或业务内容。
    entry.errors.push(error.name === 'TimeoutError' ? 'timeout' : 'inspection-error')
  }
  entry.errors.push(...problems.splice(0))
  entry.errors = [...new Set(entry.errors)]
  entry.status = entry.errors.length ? 'FAIL' : baseline && !entry.controls?.length ? 'UNMEASURED' : 'PASS'
  return entry
}

async function worker(browser, jobs, output, onResult, dpr) {
  const context = await browser.newContext({
    deviceScaleFactor: dpr, colorScheme: 'light', locale: 'zh-CN',
    reducedMotion: 'reduce', serviceWorkers: 'block', acceptDownloads: false,
  })
  try {
    const problems = []
    await context.route('**/*', route => {
      const request = route.request()
      const url = new URL(request.url())
      if (url.origin === origin && !/^\/api(?:\/|$)/.test(url.pathname) && ['GET', 'HEAD'].includes(request.method())) {
        return route.continue()
      }
      problems.push('blocked-network-request')
      return route.abort()
    })
    await context.routeWebSocket('**/*', socket => {
      // 本机 Vite 的热更新连接不访问任何业务服务。
      if (new URL(socket.url()).origin === 'ws://127.0.0.1:5174') socket.connectToServer()
      else {
        problems.push('blocked-websocket')
        return socket.close()
      }
    })
    // 先创建独立的 PNG 解码页，让被测页保持前台。后台页的两帧等待会受浏览器节流。
    const blank = jobs[0]?.viewport === desktop ? await context.newPage() : undefined
    const page = await context.newPage()
    page.setDefaultTimeout(10000)
    page.on('pageerror', () => problems.push('page-error'))
    page.on('response', response => {
      if (response.status() >= 400) problems.push('HTTP-' + response.status())
    })
    while (jobs.length) {
      const { screen, viewport } = jobs.shift()
      onResult(await inspect(page, blank, screen, viewport, output, problems))
    }
  } finally {
    await context.close()
  }
}

async function main() {
  const bytes = await readFile(join(web, 'acceptance', 'manifest.json'))
  const manifest = JSON.parse(bytes)
  const ids = new Set(process.argv.slice(2))
  if (!manifest.length || new Set(manifest.map(s => s.id)).size !== manifest.length ||
    manifest.some(s => !/^[AB]\d\d\.\d\d$/.test(s.id))) throw Error('画框清单无效')
  const screens = manifest.filter(s => !ids.size || ids.has(s.id))
  if (ids.size && ids.size !== screens.length) throw Error('画框编号不存在，请检查清单')
  const target = join(web, 'target')
  await mkdir(target, { recursive: true })
  const started = new Date().toISOString()
  const output = await mkdtemp(join(target, 'visual-' + started.replace(/[:.]/g, '-') + '-'))
  console.log(output)
  const results = []
  let progress = Promise.resolve()
  const onResult = result => {
    results.push(result)
    // 并行浏览器共享单一日志写入序列。即便中断，已完成样本也可单独核查。
    progress = progress.then(() => appendFile(join(output, 'progress.jsonl'), JSON.stringify(result) + '\n'))
    if (result.errors.length) console.warn(result.id, result.viewport, result.errors.join(', '))
    if (results.length % 20 === 0) console.log('完成检查', results.length)
  }
  const browser = await chromium.launch({ executablePath: chromium.executablePath() })
  const meta = {
    started, origin, tolerance, desktop, widths, zoom, node: process.version, browser: browser.version(),
    commit: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: web, encoding: 'utf8' }).trim(),
    manifestSha256: digest(bytes), screens: screens.map(s => s.id), responsiveSample: screens.map(s => s.id),
  }
  try {
    await writeFile(join(output, 'environment.json'), JSON.stringify(meta, null, 2))
    const pool = async (jobs, dpr) => {
      // 原图解码会同时持有多张像素缓冲，限制并发。重排检查按视口分组，可复用窗口。
      const limit = jobs[0].viewport === desktop ? 4 : 8
      const count = Math.min(jobs.length, availableParallelism(), limit)
      await Promise.all(Array.from({ length: count }, () => worker(browser, jobs, output, onResult, dpr)))
    }
    await pool(screens.map(screen => ({ screen, viewport: desktop })), 1)
    await pool(widths.flatMap(viewport => screens.map(screen => ({ screen, viewport }))), 1)
    await pool(screens.map(screen => ({ screen, viewport: zoom })), 2)
  } finally {
    await browser.close()
    await progress
  }
  const layout = results.filter(r => r.viewport === 'design')
  const narrow = results.filter(r => r.viewport !== 'design')
  const count = (rows, status) => rows.filter(row => row.status === status).length
  const summary = {
    finished: new Date().toISOString(),
    coverage: {
      layers: layout.filter(r => r.coverage === 'layers').length,
      canvas: layout.filter(r => r.coverage === 'canvas').length,
      containersOnly: layout.filter(r => r.coverage === 'structure' && r.controls?.length).length,
      unmeasured: layout.filter(r => r.coverage === 'structure' && !r.controls?.length).length,
    },
    geometry: { total: layout.length, passed: count(layout, 'PASS'), failed: count(layout, 'FAIL'),
      unmeasured: count(layout, 'UNMEASURED'), markers: layout.reduce((n, r) => n + (r.controls?.length ?? 0), 0) },
    responsive: { total: narrow.length, passed: count(narrow, 'PASS'), failed: count(narrow, 'FAIL') },
    pixels: { compared: layout.filter(r => r.pixels?.status === 'COMPARED').length,
      changed: layout.filter(r => r.pixels?.changed).length,
      missing: layout.filter(r => r.pixels?.status === 'NO_REFERENCE').length,
      sizeMismatch: layout.filter(r => r.pixels?.status === 'SIZE_MISMATCH').length,
      notRun: layout.filter(r => !r.pixels).length },
    failures: results.filter(r => r.errors.length).map(({ id, viewport, errors }) => ({ id, viewport, errors })),
  }
  console.log(JSON.stringify({ ...summary, failures: summary.failures.length }))
  await writeFile(join(output, 'summary.json'), JSON.stringify(summary, null, 2))
  if (summary.failures.length || summary.geometry.passed !== screens.length ||
      summary.pixels.compared !== screens.length || summary.responsive.passed !== screens.length * (widths.length + 1)) {
    process.exitCode = 1
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main()
