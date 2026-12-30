/**
 * 将本地 Ardot 的只读图层导出转为验收场景。仅保留版面、控件和虚构示例，
 * 不执行原型脚本或解析外部链接。页面分域保存，避免生产入口依赖这些样例。
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
const web = fileURLToPath(new URL('../', import.meta.url))
const read = path => JSON.parse(readFileSync(path, 'utf8'))
const manifest = read(join(web,'acceptance/manifest.json'))
const out = join(web,'acceptance/scenes')
const source = join(web,'target/v3-input')
mkdirSync(out, {recursive:true})

function color(paints) {
  const paint = paints?.find(p => p.visible && p.type === 'SOLID')
  if (!paint) return
  const { r, g, b } = paint.color
  return '#' + [r,g,b,...(paint.opacity < 1 ? [paint.opacity] : [])].map(v=>Math.round(v*255).toString(16).padStart(2,'0')).join('')
}
function role(n) {
  if (n.type==='TEXT') return 'text'
  if (n.mainComponent?.id==='4:4073') return 'logo'
  if (n.name==='桌面窗口控制') return 'controls'
  if (n.name==='同意选项') return 'check'
  if (n.name.startsWith('操作 /')) return 'action'
  // 带说明和操作的状态卡片需保留子控件，只有单标签才折叠成徽标。
  if (n.name.startsWith('状态 /') && n.children?.length===1) return 'badge'
  if (/^(输入|表单)\s*\//.test(n.name)) return 'field'
  if (n.type==='VECTOR') return 'vector'
  if (n.type==='ELLIPSE') return 'circle'
  if (/^分隔|分割线/.test(n.name)) return 'rule'
  if (n.layout==='horizontal' && n.children?.length===1) return 'badge'
  return 'group'
}

function convert(n) {
  const kind=role(n)
  const label=['badge','action','field'].includes(kind)?n.children?.find(c=>c.type==='TEXT'):kind==='text'?n:null
  const x=n.x==='auto'?0:n.x, y=n.y==='auto'?0:n.y
  const node={ id:n.id, kind, box:[x,y,n.width,n.height], name:kind==='text'?undefined:n.name, text:label?.characters,
    bg:kind!=='text'?color(n.fills):undefined, border:color(n.strokes), radius:n.cornerRadius||undefined,
    font:label?[label.fontSize,label.lineHeight?.value||label.fontSize*1.5,({Bold:700,'Semi Bold':600,Medium:500})[label.fontName?.style]||400,color(label.fills)||'#111111']:undefined,
    align:label?.textAlignHorizontal==='RIGHT'?'right':label?.textAlignHorizontal==='CENTER'?'center':undefined }
  if(kind==='group' && n.children?.length) node.children=n.children.map(convert)
  if(kind==='field')node.inset=Number(label?.x)||24
  return node
}
// 项目侧栏与审核员侧栏是两个不同的 Ardot 主组件。仅普通侧栏的公共文字与几何进入业务包。
function extractNavigation() {
  const raw=join(source,'4-4072.json')
  if (!existsSync(raw)) return
  const nav=read(raw)
  if (nav.id!=='4:4072' || nav.width!==280 || nav.height!==1362) throw Error('项目导航主组件不符')
  const entries=nav.children.filter(n=>n.name.startsWith('导航 /')).sort((a,b)=>a.y-b.y)
  const items=entries.map((icon,i)=>{
    const title=nav.children.find(n=>n.type==='TEXT' && n.characters===icon.name.split('/')[1].trim())
    if(!title) throw Error(icon.id)
    return {id:'B'+String(i+1).padStart(2,'0'), name:title.characters, icon:icon.id, label:title.id,
      iconTop:icon.y, titleTop:title.y, color:color(title.fills)}
  })
  if(items.length!==18) throw Error('导航入口数量不符')
  const data={component:nav.id,items}
  writeFileSync(join(web,'src/assets/v3/navigation.json'), JSON.stringify(data,null,2)+'\n')
}
extractNavigation()
const groups = {}
let count=0
for(const {id,nodeId} of manifest) {
  const raw=join(source,id+'.json')
  if(!existsSync(raw))throw Error('缺少 Ardot 定稿画框 '+id)
  const frame=read(raw)
  if(frame.id!==nodeId||!frame.name?.startsWith(id)||frame.width!==2560||frame.height!==1392||!frame.children?.length)throw Error(id)
  const login=frame.children.some(n=>n.id==='4:4209'||n.mainComponent?.id==='4:4209')
  const account=!login && id.startsWith('A')
  const content=frame.children.filter(n=>n.id!=='4:4209'&&n.mainComponent?.id!=='4:4209'&&
    !(n.x===0&&n.y===0&&n.height===30)&&!(n.x===0&&n.y===30&&n.width===280)&&n.name!=='选中模块')
  const scene={ layout:login?'login':account?'account':'business', nodes:content.map(convert) }
  const rail=frame.children.find(n=>n.y===30&&n.x===0&&n.width===280)
  if(rail?.id==='7:190'||rail?.mainComponent?.id==='7:190'){
    scene.reviewer=true
    if(rail.id==='7:190')writeFileSync(join(web,'acceptance/reviewer.json'),JSON.stringify(convert(rail),null,2)+'\n')
  }
  const key=id.slice(0,3)
  groups[key]??={}
  groups[key][id]=scene
  count++
}
for(const [key,items] of Object.entries(groups)) {
  const dest=join(out,key+'.json')
  const rows=Object.entries(items).map(([id,scene])=>'  '+JSON.stringify(id)+': '+JSON.stringify(scene))
  writeFileSync(dest,'{'+'\n'+rows.join(',\n')+'\n}\n')
}
console.log('Ardot 图层已转为控件数据',count,'/',manifest.length)
