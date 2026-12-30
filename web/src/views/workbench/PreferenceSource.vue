<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Values } from '@/stores/modules/drafts'
import { useDrafts } from '@/stores/modules/drafts'
defineProps<{ values:Values }>()
const emit = defineEmits<{update:[patch:Values]}>()
const drafts = useDrafts()
const current = computed(() => drafts.entries['/workspace/preferences/preferences']?.values)
const active = ref('')
const fields = ['偏好内容','作用范围','使用助手','使用目的']
</script>
<template>
  <div class="sources">
    <h2>核查偏好来源</h2>
    <p class="bench-note">逐项核对本次登录的偏好草稿。启用、停用和移除状态以服务端记录为准。</p>
    <section v-for="name in fields" :key="name">
      <div class="row">
        <div><strong>{{ name }}</strong><p>{{ current?.[name] || '尚未填写' }}</p></div>
        <span>{{ current?.[name] ? '本次草稿' : '待核查' }}</span>
        <button type="button" :aria-expanded="active===name" @click="active=active===name?'':name">核对来源</button>
      </div>
      <div v-if="active===name" class="bench-between">
        <RouterLink to="/workspace/preferences/preferences">查看偏好草稿　›</RouterLink>
        <button type="button" :disabled="!current?.[name]" @click="emit('update',{来源:name,原始依据:current![name]})">带入原始依据</button>
      </div>
    </section>
    <p class="rail-note">候选偏好需要核实来源与适用范围。<br><RouterLink to="/workspace/preferences/review">查看候选审核　›</RouterLink></p>
  </div>
</template>
<style scoped>
.sources{font-size:clamp(15px,.7vw,18px);padding:clamp(0px,1.875vw,48px)}
.sources h2{font-size:clamp(20px,1.1vw,28px)}
.sources .bench-note{font-size:1em;margin-bottom:clamp(25px,2.8vw,72px)}
section{border-top:1px solid var(--border)}
.row{min-height:clamp(116px,6.48vw,166px);display:flex;align-items:center;flex-wrap:wrap;gap:16px;padding:16px 1.1vw}
.row>div{flex:1;min-width:120px}.row p{margin:16px 0 0;color:var(--muted)}
.row span{background:light-dark(#fff3e7,var(--warning-bg));padding:10px 16px;color:var(--warning);min-width:min(142px,32%);text-align:center}
.row button{width:clamp(115px,7.77vw,199px);min-height:48px}
.sources .rail-note{margin-top:clamp(22px,2.3vw,59px);background:light-dark(#eaf1fd,var(--accent-bg));min-height:clamp(98px,4.6vw,118px)}
</style>
