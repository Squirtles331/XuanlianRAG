/** 逐张比较业务应用与原始 Ardot 导出图。页面显示的内容和权限不同，只报告实际差异，不推导业务验收结论。 */
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from '@playwright/test'
import { comparePixels } from './visual.mjs'

const web = fileURLToPath(new URL('../', import.meta.url))
const run = process.argv[2] || ''
assert.match(run, /^workbench-[\w-]+$/)
const target = join(web, 'target')
const source = join(target, run)
const manifest = JSON.parse(await readFile(join(web, 'acceptance/manifest.json'), 'utf8'))
const rows = (await readFile(join(source, 'progress.jsonl'), 'utf8')).trim().split(/\r?\n/).map(line => JSON.parse(line))
const byId = new Map(rows.map(row => [row.id, row]))
assert.equal(byId.size, 263)
assert.equal(manifest.length, byId.size)
const digest = data => createHash('sha256').update(data).digest('hex')
const output = await mkdtemp(join(source, 'comparison-'))
console.log(output)
const browser = await chromium.launch(existsSync(chromium.executablePath()) ? { executablePath: chromium.executablePath() } : { channel: 'chrome' })
const results = []
const pending = [...manifest]
async function worker() {
  const page = await browser.newPage({ offline: true })
  try {
    while (pending.length) {
      const { id, nodeId, title } = pending.shift()
      assert.match(id, /^[AB]\d{2}\.\d{2}$/)
      const row = byId.get(id)
      const actual = await readFile(join(source, id + '.png'))
      const reference = await readFile(join(target, 'v3-reference', id + '.png'))
      assert.equal(digest(actual), row.sha256)
      const [first, second] = [reference, actual].map(png => png.toString('base64'))
      const { image, ...comparison } = await page.evaluate(comparePixels, [first, second])
      assert.equal(comparison.status, 'COMPARED', id)
      assert.equal(comparison.count, 2560 * 1392)
      if (image) await writeFile(join(output, id + '.png'), Buffer.from(image, 'base64'))
      results.push({ id, nodeId, title, path: row.path, reference: digest(reference), actual: row.sha256, ...comparison })
      if (results.length % 50 === 0) console.log('已比较', results.length)
    }
  } finally { await page.close() }
}

try {
  await Promise.all([worker(), worker(), worker()])
  const summary = {
    run, compared: results.length, different: results.filter(r => r.changed).length,
    meanChangedFraction: results.reduce((n, r) => n + r.ratio, 0) / results.length,
  }
  await writeFile(join(output, 'measurements.json'), JSON.stringify({ summary, results: results.sort((a,b) => a.id.localeCompare(b.id)) }, null, 2))
  console.log(JSON.stringify(summary))
} finally { await browser.close() }
