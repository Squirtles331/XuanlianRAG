/**
 * 将 Chromium 的实际坐标独立对照本地 Ardot 原始节点，避免只校验渲染器自行提供的标记。
 * 仅适用于已读取完整图层、且采集了原尺寸浏览器数据的画框。缺失源数据时显式失败。
 */
import { strict as assert } from 'node:assert'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

const web = fileURLToPath(new URL('../', import.meta.url))
const run = process.argv[2] || ''
assert.match(run, /^visual-[a-zA-Z0-9-]+$/, '请传入 target 下的 visual-* 目录名')
const progress = await readFile(join(web, 'target', run, 'progress.jsonl'), 'utf8')
const rows = progress.trim().split(/\r?\n/).map(line => JSON.parse(line))
const samples = rows.filter(row => row.viewport === 'design' && ['canvas','layers'].includes(row.coverage))
assert.ok(samples.length > 0, '找不到使用完整图层的原尺寸样本')
const frames = []
const navSource = await readFile(join(web,'target/v3-input/4-4072.json'))
const nav = JSON.parse(navSource)
assert.equal(nav.id, '4:4072')
let navFrames=0, navMaxDelta=0
const reviewer = samples.some(r=>r.controls.some(c=>c.node==='7:192'))
  ? JSON.parse(await readFile(join(web,'target/v3-input/B01.10.json'),'utf8')).children.find(n=>n.id==='7:190')
  : undefined
for (const row of samples) {
  assert.match(row.id, /^[AB]\d{2}\.\d{2}$/)
  assert.equal(row.status, 'PASS')
  const source = await readFile(join(web, 'target', 'v3-input', row.id + '.json'))
  const frame = JSON.parse(source)
  assert.equal(frame.id, row.nodeId)
  const rail=frame.children.find(n=>n.mainComponent?.id===nav.id)
  if(rail){
    assert.equal(row.navigation.length,36)
    for(const [id,...actual] of row.navigation){
      const node=nav.children.find(n=>n.id===id)
      assert.ok(node)
      const expected=[rail.x+node.x,rail.y+node.y,node.width,node.height]
      navMaxDelta=Math.max(navMaxDelta,...expected.map((value,i)=>Math.abs(value-actual[i])))
      assert.ok(navMaxDelta<=4,row.id+' '+id)
    }
    navFrames++
  }
  assert.deepEqual([frame.width, frame.height], [2560, 1392])
  const positions = new Map()
  function visit(node, x, y) {
    x += Number(node.x) || 0
    y += Number(node.y) || 0
    positions.set(node.id, [x, y, node.width, node.height])
    const children = node.mainComponent?.id==='7:190' ? reviewer?.children : node.children
    for (const child of children ?? []) visit(child, x, y)
  }
  for (const child of frame.children) visit(child, 0, 0)
  assert.ok(row.controls.length > 0)
  let maxDelta = 0
  for (const point of row.controls) {
    const expected = positions.get(point.node)
    assert.ok(expected, row.id + ' ' + point.node)
    assert.equal(point.actual.length, 4)
    maxDelta = Math.max(maxDelta, ...expected.map((value,i) => Math.abs(value - point.actual[i])))
    assert.ok(maxDelta <= 4, row.id + ' ' + point.node)
  }
  frames.push({ id:row.id, count:row.controls.length, maxDelta, sha256:createHash('sha256').update(source).digest('hex') })
}
console.log(JSON.stringify({ run, frames:frames.sort((a,b)=>a.id.localeCompare(b.id)) }))
console.log(JSON.stringify({ navigation:{frames:navFrames,nodesPerFrame:36,maxDelta:navMaxDelta,sha256:createHash('sha256').update(navSource).digest('hex')},total:frames.length, points:frames.reduce((sum,f)=>sum+f.count,0), maxDelta:Math.max(...frames.map(f=>f.maxDelta)) }))
