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
const manifest = JSON.parse(await readFile(join(web, 'acceptance', 'manifest.json'), 'utf8'))
const metadata = JSON.parse(await readFile(join(web, 'target', run, 'environment.json'), 'utf8'))
assert.deepEqual(samples.map(row => row.id).sort(), [...metadata.screens].sort(), '原尺寸采集不完整')
const canvasParts = ['4:2973','4:2974','4:2975','4:2976','4:2977','4:2978','4:2979','4:2980',
  '4:2981','4:2982','4:2983','4:2985','4:2988','4:2991','4:2994','4:2997','4:3000','4:3005',
  '4:3049','4:3009','4:3011','4:3013','4:3015','4:3017']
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
  assert.equal(manifest.find(item => item.id === row.id)?.nodeId, frame.id)
  assert.equal(row.pixels?.status, 'COMPARED', row.id)
  for (const [path, hash] of [
    [join(web, 'target', 'v3-reference', row.id + '.png'), row.pixels.referenceSha256],
    [join(web, 'target', run, row.id + '-design.png'), row.sha256],
  ]) assert.equal(createHash('sha256').update(await readFile(path)).digest('hex'), hash, row.id)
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
  // 从源树反向核对，防止容器坐标正确但内部文字、操作或图标被遗漏。
  // 只有单标签控件和带密码眼图标的输入框可以将文字合并到父元素。
  const measured = new Set(row.controls.map(point => point.node))
  assert.equal(measured.size, row.controls.length, row.id+' 重复节点')
  function requireContent(node, parent) {
    if (node.type === 'TEXT') {
      const merged = parent && measured.has(parent.id) &&
        (parent.children?.length === 1 || parent.name.startsWith('输入 /'))
      assert.ok(measured.has(node.id) || merged, row.id+' 缺少文字 '+node.id)
    }
    if (['请求量曲线','打开详情','个人头像 / 默认图形','同意选项'].includes(node.name)) {
      assert.ok(measured.has(node.id), row.id+' 缺少图形或控件 '+node.id)
    }
    for (const child of node.children ?? []) requireContent(child, node)
  }
  if (row.coverage === 'canvas') {
    for (const id of canvasParts) assert.ok(measured.has(id), row.id+' 缺少画布控件 '+id)
  } else {
    for (const node of frame.children) {
      if (node.id === '4:4209' || node.mainComponent?.id === '4:4209' ||
        (node.x === 0 && node.y === 0 && node.height === 30) || node.mainComponent?.id === nav.id) continue
      requireContent(node.mainComponent?.id === '7:190' ? reviewer : node)
    }
  }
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
