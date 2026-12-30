<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Values } from '@/stores/modules/drafts'

const props = defineProps<{ values: Values }>()
const emit = defineEmits<{ update:[patch:Values] }>()
const roles = ['项目顾问','项目负责人','独立审核员','知识运营','编排人员','平台运维','只读成员']
const actions = ['原文','编辑','确认事实','独立签核','发布','治理']
const selected = ref(roles.includes(props.values.申请角色) ? props.values.申请角色 : roles[0])
const mapping = computed<Record<string,string[]>>(() => JSON.parse(props.values.权限清单 || '{}'))
function pick(role:string) {
  selected.value = role
  emit('update',{申请角色:role, 权限:(mapping.value[role] || []).join('、')})
}
function toggle(role:string,action:string) {
  const previous = mapping.value[role] || []
  const entries = previous.includes(action) ? previous.filter(k=>k!==action) : [...previous,action]
  selected.value = role
  emit('update',{申请角色:role,权限:entries.join('、'),权限清单:JSON.stringify({...mapping.value,[role]:entries})})
}
</script>
<template>
  <h2>项目角色权限矩阵</h2>
  <p class="bench-note">选择角色和拟申请的权限。空白表示未选择，实际权限须由项目服务核实。</p>
  <div class="matrix">
    <table>
      <thead><tr><th>角色</th><th v-for="action in actions" :key="action">{{ action }}</th></tr></thead>
      <tbody>
        <tr v-for="role in roles" :key="role" :class="{active:role===selected}">
          <th scope="row"><button type="button" @click="pick(role)">{{ role }}</button></th>
          <td v-for="action in actions" :key="action">
            <button type="button" :aria-label="role+' · '+action" :aria-pressed="!!mapping[role]?.includes(action)" @click="toggle(role,action)">
              {{ mapping[role]?.includes(action) ? '拟申请' : '—' }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <p class="bench-note">当前角色　{{ selected }}。提交前需核对项目、用途、期限和职责分离要求。勾选不会授予权限。</p>
</template>
<style scoped>
.matrix{overflow:auto;border:1px solid var(--border);border-radius:16px}
table{min-width:740px;border-collapse:collapse;width:100%}
td,th{text-align:center;padding:0;border-bottom:1px solid light-dark(#e6e6e6,var(--border));min-width:94px;height:clamp(60px,3.64vw,93px)}
thead{background:var(--bg)}
.active{background:var(--accent-bg)}
@media(min-width:1800px){
  .matrix{margin:91px 0 44px;max-width:1340px}
  .matrix button{font-size:20px}
}
th:first-child{width:20%}
button{width:100%;height:100%;border:0;background:none;color:var(--muted)}
button:hover,button[aria-pressed=true]{background:var(--accent-bg);color:var(--brand)}
th button{font-weight:600;color:var(--ink)}
</style>
