<script setup lang="ts">
import { computed, inject, ref, type CSSProperties } from 'vue'
import type { DesignNode } from './types'
import { interaction } from './review'
import { destination } from './journeys'
import avatar from './assets/avatar.svg'
import openDetail from './assets/open-detail.svg'
import requests from './assets/requests.svg'

const props = defineProps<{ node:DesignNode; originX:number; originY:number; depth:number; parent?:string }>()
const ui = inject(interaction)!
const box=computed(()=>props.node.box)
const left=computed(()=>props.originX+box.value[0])
const top=computed(()=>props.originY+box.value[1])
const field=computed(()=>props.node.name?.split('/').at(-1)?.trim() ?? '')
const title=computed(()=>{
  const text = props.node.text || field.value
  if (props.node.id==='4:1903'||props.node.id==='4:1912')return (ui.values.paragraph||'4:1903')===props.node.id?'已选择本段':'选用此段'
  if (props.node.id==='4:1895' && ui.values.paragraph==='4:1912')return '已选用周工的修改 · 其余章节沿用 v9'
  if (props.node.id==='4:1923' && ui.values['4:1824']) return ui.values['4:1824']
  if (props.node.id==='4:2275' && ui.selected[props.node.id])return ''
  // 检索条数会随着编辑改变，版本 8 是快照版本号，必须保留。
  if (ui.values.topK && /^B02\.1[3-7]$/.test(ui.screen)) {
    return text.replace(/8 条/g, () => ui.values.topK + ' 条')
  }
  return text
})
const revealPassword=ref(false)
const password=computed(()=>props.node.kind==='field' && field.value.includes('密码'))
const placeholder=computed(()=>password.value || /^请|^搜索|^输入|…$/.test(title.value))
const isComposer=computed(()=>props.node.kind==='text' && /输入问题，或添加|追问这|请补充你的/.test(title.value))
const paragraph=computed(()=>['4:1821','4:1824','4:1827'].includes(props.node.id))
const editable=computed(()=>props.node.kind==='field' || isComposer.value || paragraph.value ||
  ['4:1864','4:2263','4:2274'].includes(props.node.id) ||
  (props.node.kind==='group' && ['最近会话','产线范围','比较区间'].includes(props.node.name??'') && props.node.children?.length===1))
const readonly=computed(()=>/^(当前已保存|生效范围|当前权限|登录设备|安全状态|下一步)$/.test(field.value))
const key=computed(()=>field.value==='复核说明'?'reason':/^(新值|调整草稿|返回片段上限)$/.test(field.value)?'topK':props.node.id)
const model=computed({
  get:()=>ui.values[key.value] ?? (['4:2263','4:2274'].includes(key.value) ? props.node.children?.[0].text??'' : placeholder.value?'':props.node.text??''),
  set:v=>{
    ui.values[key.value] = key.value==='topK' ? v.replace(/\s*条$/, '').trim() : v
    if (field.value==='复核说明') delete ui.values.reasonError
  },
})
const reference:Record<string,string> = {
 '4:355':'核对原文    2 / 2','4:366':'班组记录    v2','4:367':'表 2    ·    装配一线',
 '4:369':'班组登记时长','4:370':'装配一线本月班组登记总时长为 130 小时。','4:372':'其中包含 4 小时计划检修。'
}
const display=computed(()=>ui.values.source==='2' && reference[props.node.id] || (props.node.text && title.value))
const action=computed(()=>props.node.kind==='action' ||
  (props.parent==='审核员导航' && ['一期建设报告','验收附件清单','切换记录'].includes(title.value)) ||
  (props.node.kind==='text' && (props.node.font?.[0]??16)<22 && !/^(导航 \/|核对开机时长|继续编写方案|处理审核意见)/.test(props.parent??'') && (!!destination(ui.screen,title.value)||/^(全部功能|查看详情|设计预览|选择问答方式|反馈纠错|重发|重新发送|查看原文|×|全部记录|返回|查看全部|选择资料)/.test(title.value))) ||
  (props.node.kind==='group' && /^(导航 \/|核对开机时长|继续编写方案|处理审核意见)/.test(props.node.name??'')))
const disabled=computed(()=> (ui.screen==='B08.07' && /^(保存草稿|提交审核)$/.test(title.value)) ||
 (ui.screen==='B12.10' && title.value==='再次发送') || (ui.screen==='B09.04' && title.value==='签核通过') || (ui.screen==='B02.04' && (title.value==='上一条' && ui.values.source!=='2' || title.value==='下一条' && ui.values.source==='2')) || /^(不可用|不可选|扫描中|已停用|采纳原结论|用于知识问答|提交等级|暂不可用)$/.test(title.value))
const tag=computed(()=>action.value?'button':props.node.kind==='group'?'section':'span')
const buttons=computed(()=>title.value.split(/\s{5,}/))
const multi=computed(()=>props.node.kind==='text'&&buttons.value.length>1&&!title.value.includes('/')&&buttons.value.some(label=>!!destination(ui.screen,label)))
const ordered=computed(()=>[...props.node.children??[]].sort((a,b)=>Math.abs(a.box[1]-b.box[1])<16?a.box[0]-b.box[0]:a.box[1]-b.box[1]))
// 原稿中的一组路径导出为一个可缩放的图标或曲线，坐标轴文字仍使用 DOM。
const vector=computed(()=>{
  if (props.node.name==='个人头像 / 默认图形') return avatar
  if (props.node.name==='打开详情') return openDetail
  if (props.node.name==='请求量曲线') return requests
  return undefined
})
const classes=computed(()=>{
 const n=props.node
 const [x,y,w,h]=box.value
 return ['piece',n.kind,{
   activated:ui.selected[n.id] || n.id===ui.values.library,
   'document-text':paragraph.value, 'original-selection':n.id==='4:1823',
   'node-button':action.value, 'editor':editable.value,
   'single-line':n.kind==='text' && h<=(n.font?.[1]??0)+1,
   titled:n.kind==='text' && (n.font?.[0]??16)>=26,
   'header-label':props.depth===0 && y<179 && x>280 && ui.screen.startsWith('B'),
   'right-panel':props.depth===0 && x>=1700 && h>1050,
   'main-panel':props.depth===0 && w===1472,
   'design-card':n.kind==='group' && w>450 && w<720 && h>115 && h<300,
   'inner-box':n.kind==='group' && (n.bg||n.border) && h>75 && props.depth>0,
   'nav-area':n.name==='个人中心导航', 'is-empty':!n.children?.length && n.kind==='group' && !editable.value,
   'side-history':n.name==='历史会话',
   'selected-line':n.name?.includes('选中')&&h<8,
   'link-text':n.kind==='text'&&action.value, 'source-line':multi.value, 'composer-box':/^(快捷发起任务|继续提问|补充提问)$/.test(n.name??''),
   'card-question':n.name==='用户提问', 'is-reply':n.name==='来源阅读器',
   'nav-breadcrumb':n.kind==='text'&&y<80&&x>280, 'short-action':n.kind==='action'&&w<100,
   'primary-action':n.kind==='action'&&['#000000','#16273f','#111111'].includes(n.bg??''),
 }]
})
const style=computed<CSSProperties>(()=>{
 const n=props.node
 const [x,y,w,h]=box.value
 const f=n.font ?? (editable.value ? n.children?.[0]?.font : undefined)
 const fs=f?.[0]??18
 // Noto Sans SC 在 Chromium 与 Ardot 中按不同方式取整行框基线。
 const ascent = [36,48].includes(fs) ? 2 : [16,21,22,25,26,28,29,32,35,38,40,44].includes(fs)
   || (fs===19 && f?.[1]===29) || (fs===23 && f?.[1]===34) || (fs===27 && f?.[1]===41) ? 1 : 0
 return {left:x+'px',top:y+'px',width:w+'px',height:h+'px',backgroundColor:n.bg,
  boxShadow:n.border?'inset 0 0 0 1px '+n.border:undefined, borderRadius:n.kind==='circle'?'50%':(n.radius??0)+'px',
  fontSize:fs+'px',lineHeight:(f?.[1]??27)+'px',fontWeight:f?.[2],color:f?.[3],textAlign:n.align??(n.kind==='text'||editable.value?'left':'center'),
  '--inset':(n.inset??(editable.value?n.children?.[0]?.box[0]:0)??0)+'px','--compact':Math.max(14,Math.min(28,Math.round(fs*0.82)))+'px',
  '--baseline':-ascent+'px', '--line-width':w+'px',
  '--field-lift':n.kind==='field'?'4px':n.kind==='group' && editable.value?'2px':'0px',
  '--plot-left':props.parent==='运行趋势' ? (x/1344)*100+'%' : undefined,
  '--plot-top':props.parent==='运行趋势' ? (y/355)*100+'%' : undefined,
 }
})
const mark=computed(()=>!['rule','vector','circle'].includes(props.node.kind)
 ? [left.value,top.value,box.value[2],box.value[3]].join(',') : undefined)
function trigger() {
 if(action.value)ui.move(title.value,props.node.id)
}
</script>

<template>
  <img v-if="vector" class="piece illustration" :style="style" :src="vector" :data-design-id="node.id" :data-design-rect="mark"
    :alt="vector===requests?'最近六小时的请求总量与失败数，每十五分钟采样一次':''">
  <img v-else-if="node.kind==='logo'" :data-design-id="node.id" :data-design-rect="mark" class="piece logo" :style="style" src="@/assets/v3/logo.svg" alt="知库助手">
  <img v-else-if="node.kind==='controls'" :data-design-id="node.id" :data-design-rect="mark" class="piece controls" :style="style" src="@/assets/v3/controls.svg" alt="">
  <input v-else-if="node.kind==='check'" :class="classes" :style="style" type="checkbox" :data-design-id="node.id" :data-design-rect="mark" aria-label="同意选项">
  <textarea v-else-if="paragraph" v-model="model" :class="classes" :style="style" :data-design-id="node.id" :data-design-rect="mark"
    :aria-label="({'4:1821':'3.1 接入现状','4:1824':'3.2 建设任务','4:1827':'3.3 预算与风险'} as Record<string,string>)[node.id]" maxlength="2000" rows="3" />
  <template v-else-if="editable && node.kind==='field' && (box[3]>=120 || node.text?.includes('\n'))">
    <textarea v-model="model" :class="classes" :style="style" :data-design-id="node.id" :data-design-rect="mark"
      :aria-label="field" :aria-invalid="!!(field==='复核说明' && ui.values.reasonError)" autocomplete="off"
      :readonly="readonly" :placeholder="placeholder?title:undefined" maxlength="2000" rows="4" />
    <p v-if="field==='复核说明' && ui.values.reasonError" class="field-error" role="alert">{{ ui.values.reasonError }}</p>
  </template>
  <div v-else-if="password" class="piece password-box" :style="style" :data-design-id="node.id" :data-design-rect="mark">
    <input class="editor" v-model="model" :aria-label="field" :type="revealPassword?'text':'password'" autocomplete="new-password" :placeholder="title" maxlength="128" />
    <button type="button" :aria-label="(revealPassword?'隐藏':'显示')+field" :aria-pressed="revealPassword" @click="revealPassword=!revealPassword">
      <svg width="32" height="24" viewBox="0 0 32 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <path d="M2 12Q16 -5 30 12Q16 29 2 12Z"/><circle cx="16" cy="12" r="4"/><path v-if="revealPassword" d="M4 2L28 22"/>
      </svg>
    </button>
  </div>
  <input v-else-if="editable" v-model="model" :class="classes" :style="style" :data-design-id="node.id" :data-design-rect="mark"
    :aria-label="field||title" type="text" autocomplete="off" :readonly="readonly"
    :placeholder="placeholder?title:node.children?.[0]?.text" maxlength="2000" @keydown.enter.prevent="isComposer && ui.move('发送',node.id)">
  <div v-else-if="multi" :class="classes" :style="style" :data-design-id="node.id" :data-design-rect="mark">
    <button v-for="label in buttons" :key="label" @click="ui.move(label,node.id)">{{ label }}</button>
  </div>
  <component :is="tag" v-else-if="!(node.id==='4:331'&&ui.values.source==='closed')"  :class="classes" :style="style" :data-design-id="node.id" :data-design-rect="mark"
    :aria-label="node.id==='4:2275'?'核对版本及分发范围':action?title:undefined" :aria-pressed="node.id==='4:2275'?!ui.selected[node.id]:
      ['4:1903','4:1912'].includes(node.id)?title==='已选择本段':/^(通过申请|退回补充)$/.test(title) && ui.values.decision?ui.values.decision===title:ui.screen==='B02.04' && /^([12]) +/.test(title)?title[0]===(ui.values.source||'1'):undefined" :disabled="action && disabled" @click="trigger">
    <template v-if="node.children?.length">
      <ScenePart v-for="child in ordered" :key="child.id" :node="child" :origin-x="left" :origin-y="top" :depth="depth+1" :parent="node.name" />
    </template>
    <span v-else-if="node.kind==='text'" class="glyphs">{{ display }}</span>
    <template v-else>{{ display }}</template>
  </component>
</template>
