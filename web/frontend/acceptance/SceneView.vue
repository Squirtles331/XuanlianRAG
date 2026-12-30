<script setup lang="ts">
import { computed, inject } from 'vue'
import { interaction } from './review'
import BrandPanel from '@/components/BrandPanel.vue'
import ScenePart from './ScenePart.vue'
import type { Scene } from './types'

const props=defineProps<{ scene:Scene; id:string }>()
const ui=inject(interaction)!
const libraries: Record<string, string[]> = {
  '4:6388':['工厂制度库','设备维护制度 v2','已发布 · 12 份文件','企业可见','查看原文'],
  '4:6394':['调研案例库','待审批','共享申请正在复核','暂不参与检索','查看申请进度'],
  '4:6400':['个人参考资料','未发布','2 份草稿','仅本人可见','返回项目资料'],
}
function libraryPanel() {
  const info=libraries[ui.values.library]
  if(!info) return props.scene.nodes
  const copy:Record<string,string>={'4:6356':info[0],'4:6359':info[1],'4:6361':info[2],'4:6366':info[3],'4:6373':info[4]}
  return props.scene.nodes.map(n=>n.box[2]!==808 ? n : {
    ...n, children:n.children?.map(child=>copy[child.id]?{...child,text:copy[child.id]}:child),
  })
}
function conversation() {
  const query=ui.values['4:335']?.trim()
  if(!query) return props.scene.nodes
  return props.scene.nodes.map(node=>{
    if (node.name!=='历史会话') return node
    const rows=node.children??[]
    const matching=rows.filter((_,index)=>index>=3 && index<13 && rows[3+2*Math.floor((index-3)/2)].text?.includes(query))
    return {...node,children:[
      ...rows.slice(0,2),
      ...matching.map((item,index)=>({...item,box:rows[3+index].box})),
      ...(matching.length?[]:[{...rows[3],text:'没有匹配的会话'}]),
      ...rows.slice(13),
    ]}
  })
}
const nodes=computed(()=>{
  const content=props.id==='B04.01'?libraryPanel():props.id==='B02.04'?conversation():props.scene.nodes
  return [...content].sort((a,b)=>Math.abs(a.box[1]-b.box[1])<16?a.box[0]-b.box[0]:a.box[1]-b.box[1])
})
</script>
<template>
  <main :class="['scene', scene.layout, { conversation:id==='B02.04' }]">
    <BrandPanel v-if="scene.layout==='login'" />
    <ScenePart v-for="node in nodes" :key="node.id" :origin-x="0" :origin-y="0" :depth="0" :node="node" />
  </main>
</template>
