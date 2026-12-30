<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue'
import ProductNav from '@/components/ProductNav.vue'
import manifest from './manifest.json'
import { approvals, destination, journeys, roles } from './journeys'
import { scenes } from './catalog'
import { interaction } from './review'
import WorkflowCanvas from './WorkflowCanvas.vue'
import SceneView from './SceneView.vue'
import ScenePart from './ScenePart.vue'
import reviewer from './reviewer.json'
import type { DesignNode } from './types'

const ids=new Set(manifest.map(item=>item.id))
const readLocation=()=>ids.has(location.hash.slice(2))?location.hash.slice(2):'B01.01'
const id=ref(readLocation())
const frame=computed(()=>manifest.find(x=>x.id===id.value)!)
const reviewerNodes=(reviewer as unknown as DesignNode).children!
const sourceUrl=computed(()=>'https://ardot.tencent.com/file/762439363313813?node_id='+encodeURIComponent(frame.value.nodeId))
const scene=computed(()=>scenes[id.value])
const catalog=ref<HTMLDialogElement>()
const detail=ref<HTMLDialogElement>()
const search=ref('')
const pending=ref('')
const description=ref('')
const heading=ref('')
const menuMode=ref('画框')
const navOpen=ref(false)
const track=ref<string[]>([])
const paths: Record<string,Record<string,string[]>>={'业务流程':journeys,'审批分支':approvals,'角色':roles}
const domain=computed(()=>id.value.slice(0,3))
const matches=computed(()=>manifest.filter(item=>(item.id+item.title+item.domain+item.nodeId).toLowerCase().includes(search.value.trim().toLowerCase())))
const sections=computed(()=>new Set(matches.value.map(item=>item.id.slice(0,3))))
const business=computed(()=>id.value.startsWith('B'))
const login=computed(()=>scene.value?.layout==='login')

function openIndex() {
  navOpen.value=false
  catalog.value?.showModal()
}
function go(target:string) {
  if(!ids.has(target))return
  catalog.value?.close()
  detail.value?.close()
  navOpen.value=false
  location.hash='/'+target
}
function moduleOpen(code:string) {
  go(code==='profile'?'A01.10':code==='new'?'B02.01':code+'.01')
}
function step(offset:number) {
  const all=track.value.includes(id.value)?track.value:manifest.map(x=>x.id)
  const next=all[all.indexOf(id.value)+offset]
  if(next) go(next)
}
function choosePath(list:string[]) {
  track.value=list
  go(list[0])
}
function showInfo(label:string, message:string, target='') {
  heading.value=label
  description.value=message
  pending.value=target
  detail.value?.showModal()
}

const values=reactive<Record<string,string>>({})
const selected=reactive<Record<string,boolean>>({})
function move(label:string,node:string) {
  if(label==='全部功能')return openIndex()
  if(scene.value?.reviewer){
    if(label==='切换项目')return go('B01.12')
    if(label.startsWith('我的审核待办')||label==='一期建设报告'||label==='审核员')return go('B01.10')
    if(label==='验收附件清单')return go('B01.11')
    if(label==='切换记录')return go('B01.05')
  }
  if(label==='恢复默认') {
    for(const key of Object.keys(values))delete values[key]
    for(const key of Object.keys(selected))delete selected[key]
    return
  }
  if(id.value==='B08.05' && (node==='4:1903'||node==='4:1912')){
    values.paragraph=node
    return
  }
  if(id.value==='B10.06'){
    if(node==='4:2275'){selected[node]=!selected[node];return}
    if(label==='确认作废 v8' && (selected['4:2275'] || (values['4:2274']??'RP-0248').trim()!=='RP-0248' || !(values['4:2263']??'示例').trim())){
      return showInfo('核对作废对象','请填写原因、输入正确的成果编号，并勾选已核对版本及分发范围。')
    }
  }
  if(/^(已选|选择$|已选择|可选择|仅白班|仅晚班|全部班次|采用此来源|已核对|已选为依据)/.test(label)) {
    selected[node]=!selected[node]
    return
  }
  if(Object.values(approvals).some(path=>path[2]===id.value)){
    if(label==='退回补充'||label==='通过申请'){
      values.decision=label
      if(label==='退回补充') values.reason=''
      delete values.reasonError
      return
    }
    if(label==='退回并说明原因' && !values.reason?.trim()) {
      values.reasonError='请说明退回原因。'
      document.querySelector<HTMLTextAreaElement>('textarea[aria-label="复核说明"]')?.focus()
      return
    }
    if(label==='确认通过申请' && values.decision==='退回补充')return showInfo('核对审核结论','请先选择通过申请，或填写退回原因。')
  }
  if(/^B02\.1[37]$/.test(id.value) && label.startsWith('保存') && values.topK!==undefined && !/^(?:[1-9]|1\d|20)$/.test(values.topK)) return go('B02.18')
  if(id.value==='B02.04' && /^(1 +生产|2 +班组|上一条|下一条|×)/.test(label)){
    values.source=label==='×'?'closed':/^(2|下一条)/.test(label)?'2':'1'
    return
  }
  if(id.value==='B04.01' && label==='查看详情'){
    values.library=node
    delete values['4:6363']
    delete values['4:6366']
    const inspector=document.querySelector<HTMLElement>('.right-panel')
    inspector?.scrollIntoView({block:'nearest'})
    return
  }
  if(id.value==='B02.04' && label==='复制回答') {
    const response=scene.value.nodes.filter(n=>['4:324','4:325'].includes(n.id)).map(n=>n.text).join('\n')
    if(navigator.clipboard) {
      void navigator.clipboard.writeText(response).then(()=>showInfo('已复制回答','示例回答已复制到剪贴板。'),()=>showInfo('请手动复制',response))
    } else showInfo('请手动复制',response)
    return
  }
  if(label==='查看详情') {
    const item=frame.value
    const nearby=manifest.filter(x=>x.domain===item.domain&&x.id!==id.value)
    search.value=domain.value
    menuMode.value='画框'
    if(nearby.length)openIndex()
    return
  }
  if(label==='改为 8 条' || (label==='使用最新值' && id.value==='B02.18'))delete values.topK
  const target=destination(id.value,label)
  if(target) {
    if(/确认.*(作废|删除|撤回|移除|停用|切回)|注销所选|撤销并/.test(label))return showInfo(label,'此操作会改变示例的可见范围或版本。仅在本地查看确认后的画面，不会修改任何业务记录。',target)
    return go(target)
  }
  if(/^(取消|返回上一步)/.test(label))return step(-1)
  const choice=/资料|选择|附件|原件|预览|定位|查看|文件|片段/.test(label)
  showInfo(label,choice?'本地验收只使用虚构样例。可打开相应的示例资料核对界面，不会读取设备文件。':'此操作尚未接入业务服务。可通过“全部功能”检查对应状态，本次未执行任何写入。',choice?'B04.03':'')
}
provide(interaction,{move,values,selected,get screen(){return id.value}})
function sync() {
  id.value=readLocation()
  if(location.hash!=='#/'+id.value)history.replaceState(null,'','#/'+id.value)
  window.scrollTo(0,0)
}
watch(id,(value,previous)=>{
  document.title=value+' · '+frame.value.title+' | 知库助手设计验收'
  for(const key of Object.keys(values)){
    const settings=key==='topK' && /^B02\.1[3-8]$/.test(value) && /^B02\.1[3-8]$/.test(previous??'')
    const editing=['4:1821','4:1824','4:1827','paragraph'].includes(key) && /^B08\.0[3-9]$/.test(value)
    if(!settings&&!editing)delete values[key]
  }
  for(const k of Object.keys(selected))delete selected[k]
},{immediate:true})
function keyboard(e:KeyboardEvent){
  if(e.key==='Escape')navOpen.value=false
  if(e.target instanceof HTMLInputElement||e.target instanceof HTMLTextAreaElement||e.target instanceof HTMLSelectElement||detail.value?.open||catalog.value?.open)return
  if(e.key==='/' || (e.key.toLowerCase()==='k'&&(e.ctrlKey||e.metaKey))){e.preventDefault();openIndex()}
  if(e.altKey&&['ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();step(e.key==='ArrowUp'?-1:1)}
}
onMounted(()=>{sync();window.addEventListener('hashchange',sync);window.addEventListener('keydown',keyboard)})
onBeforeUnmount(()=>{window.removeEventListener('hashchange',sync);window.removeEventListener('keydown',keyboard)})
</script>

<template>
  <div :data-screen-id="id" :data-ardot-node="frame.nodeId" :data-reference="id==='B14.03'?'canvas':'layers'" :class="['screen',{business,login,reviewer:scene?.reviewer}]">
    <header v-if="!login" class="window-bar">
      <button class="menu-switch" @click="navOpen=!navOpen" aria-label="切换功能导航" v-if="business">☰</button>
      <button class="file-menu" aria-label="全部功能" title="全部功能（/） · Alt + ↑ ↓ 切换画框" @click="openIndex">
        <img src="./assets/window.svg" alt="" width="17" height="17"><span>{{ '知库助手       文件       编辑       视图       帮助' }}</span>
      </button>
      <span>{{ scene?.reviewer ? '星桥工厂     /     一期复盘' : '星桥工厂     /     二期改造' }}</span>
      <div class="window-tools" aria-hidden="true">
        <img src="./assets/minimize.svg" alt=""><img src="./assets/maximize.svg" alt=""><img src="./assets/close.svg" alt="">
      </div>
    </header>
    <button v-else class="login-menu" title="全部功能（/）" aria-label="全部功能" @click="openIndex"><span>设计验收 · 请勿输入真实凭据</span>　☰</button>
    <button v-if="navOpen" aria-label="收起导航" class="shade" @click="navOpen=false"></button>
    <aside v-if="business" class="review-sidebar" :class="{ expanded:navOpen }">
      <nav v-if="scene?.reviewer" class="scene reviewer-rail" :data-ardot-node="reviewer.id" aria-label="审核工作区">
        <ScenePart v-for="node in reviewerNodes" :key="node.id" :node="node" :origin-x="0" :origin-y="30" :depth="1" parent="审核员导航" />
      </nav>
      <ProductNav v-else :current="domain" account="林知远   /   个人中心" @open="moduleOpen" />
    </aside>
    <div v-if="id==='B14.03'" class="workflow-host"><WorkflowCanvas @go="go" /></div>
    <SceneView v-else-if="scene" :key="id" :scene="scene" :id="id" />
    <p v-else class="missing">等待画框数据 · {{ frame.title }}</p>
    <dialog class="catalog review-dialog" ref="catalog" aria-label="全部功能">
      <header><h2>知库助手 · 设计验收</h2><button aria-label="关闭目录" @click="catalog?.close()">×</button></header>
      <p>263 张界面 · 仅含虚构样例 · 不连接业务服务。斜杠打开目录，Alt + ↑ ↓ 切换画框。</p>
      <p class="review-note">
        {{ id }} {{ frame.title }} · {{ id==='B14.03'?'按 Ardot 画布节点实现':'来自 Ardot 控件图层' }}
        <a :href="sourceUrl" target="_blank" rel="noopener noreferrer">在 Ardot 打开原稿 {{ frame.nodeId }} ↗</a>
      </p>
      <div class="catalog-filters">
        <button v-for="tab in ['画框',...Object.keys(paths)]" :key="tab" :aria-pressed="tab===menuMode" @click="menuMode=tab">{{ tab }}</button>
        <button v-if="track.length" @click="track=[]">退出流程</button>
      </div>
      <template v-if="menuMode==='画框'">
        <input autofocus type="search" v-model="search" aria-label="查找画框" placeholder="画框编号、Ardot 节点 ID、标题或业务域" @keydown.enter="matches[0] && go(matches[0].id)">
        <p v-if="!matches.length">没有匹配的画框</p>
        <section v-for="code in sections" :key="code">
          <h3>{{ code }} · {{ matches.find(x=>x.id.startsWith(code))?.domain }}</h3>
          <div class="catalog-grid"><button v-for="item in matches.filter(x=>x.id.startsWith(code))" :key="item.id" @click="track=[];go(item.id)" :aria-current="id===item.id?'page':undefined">{{ item.id }}　{{ item.title }}</button></div>
        </section>
      </template>
      <template v-else>
        <section v-for="(path,name) in paths[menuMode]" :key="name">
          <h3>{{ name }} <button class="start" @click="choosePath(path)">开始查看</button></h3>
          <div class="catalog-grid"><button v-for="item in path" :key="item" @click="go(item)">{{ item }}　{{ manifest.find(x=>x.id===item)?.title }}</button></div>
        </section>
      </template>
    </dialog>
    <dialog class="review-dialog" ref="detail" :aria-label="heading">
      <header><h2>{{ heading }}</h2><button aria-label="关闭" @click="detail?.close()">×</button></header>
      <p>{{ description }}</p>
      <footer><button @click="detail?.close()">返回</button><button class="start" v-if="pending" @click="go(pending)">查看示例</button></footer>
    </dialog>
  </div>
</template>
