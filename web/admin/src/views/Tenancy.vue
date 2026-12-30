<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useAdmin } from '@/stores/admin'
import { features, tenantStatus, type Tenant, type Plan } from './tenant'
import { localTime } from './monitor'

defineOptions({ name: 'TenantManagement' })
const props = defineProps<{ page:string }>()
const admin = useAdmin()
const plans = computed(() => props.page === 'plans')
const noun = computed(() => plans.value ? '套餐' : '租户')
const list = computed(() => admin.view.tenancy?.plans ?? [])
const tenants = computed(() => admin.view.tenancy?.tenants ?? [])
const paused = computed(() => admin.stale || admin.busy)
const search = ref('')
const status = ref('')
const opened = ref(false)
const editing = ref(false)
const plan = ref<Plan>(newPlan())
const tenant = ref<Tenant>(newTenant())
const current = computed(() => plans.value ? plan.value : tenant.value)
const options = computed(() => list.value.filter(item => item.enabled || item.id === tenant.value.planId))
function newPlan(): Plan {
  return { id:'',name:'',enabled:true,maxUsers:10,description:'',features:['organization','dictionaries'] }
}
function newTenant(): Tenant {
  return { id:'',name:'',adminId:'',planId:list.value.find(item=>item.enabled)?.id || '',expiresAt:new Date(Date.now()+365*86400000).toISOString(),contact:'',phone:'',enabled:true,members:1 }
}
function changeExpiry(_value:unknown, date:unknown) {
  if (date instanceof Date && Number.isFinite(date.getTime())) tenant.value.expiresAt = date.toISOString()
}
function linked(id:string) { return tenants.value.filter(t=>t.planId===id) }
function describe(row: Plan | Tenant) {
  return 'features' in row ? (row.enabled?'正常':'已停用')
    : tenantStatus(row,list.value.find(item=>item.id===row.planId),Date.now())
}
const rows = computed(() => {
  const query=search.value.trim().toLowerCase()
  return (plans.value ? list.value : tenants.value).map(row=>({
    ...row, state: describe(row), planName:'planId' in row ? list.value.find(p=>p.id===row.planId)?.name : '',
  })).filter(row=>(!status.value || row.state===status.value) &&
    [row.id,row.name,row.planName].some(value=>value?.toLowerCase().includes(query)))
})
const columns = computed(()=>[
  { title:noun.value+'名称',slotName:'name',width:182 },
  ...(plans.value ? [
    { title:'授权功能',slotName:'features',width:260 }, { title:'人数上限',dataIndex:'maxUsers',width:110 },
    { title:'关联租户',slotName:'linked',width:105 },
  ] : [
    { title:'当前套餐',dataIndex:'planName',width:155 },{ title:'已用席位',slotName:'members',width:112 },
    { title:'有效期至',slotName:'expiresAt',width:192 },
  ]),
  { title:'状态',slotName:'state',width:115 },{ title:'操作',slotName:'action',width:194 },
])
function edit(id?:string) {
  plan.value = newPlan()
  tenant.value = newTenant()
  if (id && plans.value) {
    const row=list.value.find(item=>item.id===id)!
    plan.value={ ...row,features:[...row.features] }
  } else if (id) tenant.value={ ...tenants.value.find(item=>item.id===id)! }
  editing.value=!!id
  opened.value=true
}
const ready=computed(()=>{
  const data=current.value
  if(!/^[a-z][a-z0-9_-]{0,31}$/.test(data.id) || !data.name.trim()) return false
  if('features' in data) return data.features.length>0 && Number.isInteger(data.maxUsers)
  return !!data.planId && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(data.adminId)
    && Date.parse(data.expiresAt)>Date.now() && (!data.phone || /^\+?\d{6,20}$/.test(data.phone))
})
function payload(row: Tenant | Plan) {
  if ('features' in row) return {...row}
  const {id,name,adminId,planId,contact,phone,expiresAt,enabled}=row
  return {id,name,adminId,planId,contact,phone,expiresAt:new Date(expiresAt).toISOString(),enabled}
}
async function save(){
  if (paused.value || !ready.value) return false
  const data=payload(current.value)
  return admin.write('/'+props.page+(editing.value?'/'+data.id:''),editing.value?'PUT':'POST',data,noun.value+'已保存')
}
async function toggle(id:string) {
  const row=(plans.value?list.value:tenants.value).find(item=>item.id===id)!
  await admin.write('/'+props.page+'/'+id,'PUT',{...payload(row),enabled:!row.enabled},noun.value+'状态已更新')
}
watch(()=>props.page,()=>{ search.value='';status.value='';opened.value=false })
</script>

<template>
  <section v-if="admin.view.tenancy" class="panel stack">
    <div class="tenant-query">
      <a-input-search v-model="search" :placeholder="'搜索'+noun+'名称或编码'" allow-clear aria-label="搜索名称或编码"/>
      <a-select v-model="status" aria-label="状态筛选">
        <a-option value="">全部状态</a-option>
        <a-option v-for="item in (plans?['正常','已停用']:['正常','已停用','已到期','套餐停用'])" :key="item">{{ item }}</a-option>
      </a-select>
      <a-button @click="search='';status=''">重置</a-button>
    </div>
    <a-alert v-if="!plans && !list.some(p=>p.enabled)">请先在「租户套餐」创建并启用套餐，再开通租户。</a-alert>
    <PanelTable :key="page" :rows="rows" :columns="columns">
      <template #toolbar>
        <a-button type="primary" :disabled="paused || (!plans && !list.some(p=>p.enabled))" @click="edit()">
          <template #icon><icon-plus/></template>新增{{ noun }}
        </a-button>
        <span class="muted">{{ plans?'套餐变更会立即影响关联租户':'租户编码用于账号登录' }}</span>
      </template>
      <template #name="{ record }"><strong>{{ record.name }}</strong><div class="muted">{{ record.id }}</div></template>
      <template #features="{ record }">
        <div class="tenant-features"><a-tag v-for="code in (record.features as Plan['features'])" :key="code">{{ features[code] }}</a-tag></div>
      </template>
      <template #linked="{ record }">{{ linked(record.id).length }}</template>
      <template #members="{ record }">{{ record.members }} / {{ list.find(p=>p.id===record.planId)?.maxUsers }}</template>
      <template #expiresAt="{ record }">{{ localTime(record.expiresAt) }}</template>
      <template #state="{ record }"><a-tag :color="record.state==='正常'?'green':'orange'">{{ record.state }}</a-tag></template>
      <template #action="{ record }">
        <a-space>
          <a-link :disabled="paused" @click="edit(record.id)">{{ plans?'编辑':'编辑续期' }}</a-link>
          <a-popconfirm :content="record.enabled?'立即停止相关租户的访问和任务调度？':'确认启用？'" @ok="toggle(record.id)">
            <a-link :disabled="paused">{{ record.enabled?'停用':'启用' }}</a-link>
          </a-popconfirm>
          <a-popconfirm :content="'确认永久删除「'+record.name+'」？'" @ok="admin.write('/'+page+'/'+record.id,'DELETE',undefined,noun+'已删除')">
            <a-link status="danger" :disabled="paused || record.enabled || (plans && !!linked(record.id).length)">删除</a-link>
          </a-popconfirm>
        </a-space>
      </template>
    </PanelTable>
    <a-modal v-model:visible="opened" :title="(editing?'编辑':'新增')+noun" width="min(562px,95vw)"
      :ok-loading="admin.busy" :ok-button-props="{disabled:paused || !ready}" ok-text="保存" :on-before-ok="save" unmount-on-close>
      <a-form :model="current" layout="vertical" class="tenant-form">
        <a-form-item :label="noun+'名称'" required><a-input v-model.trim="current.name" :aria-label="noun+'名称'" :max-length="48"/></a-form-item>
        <a-form-item :label="noun+'编码'" required extra="小写字母开头，可含数字、短横线和下划线。创建后不可修改。">
          <a-input v-model.trim="current.id" :aria-label="noun+'编码'" :disabled="editing" :max-length="32" :placeholder="plans?'standard':'factory_a'"/>
        </a-form-item>
        <template v-if="plans">
          <a-form-item label="功能授权" required>
            <a-checkbox-group v-model="plan.features" class="tenant-features">
              <a-checkbox v-for="(label,id) in features" :key="id" :value="id">{{ label }}</a-checkbox>
            </a-checkbox-group>
          </a-form-item>
          <a-form-item label="人数上限" required extra="包括管理员和停用账号。"><a-input-number v-model="plan.maxUsers" :min="1" :max="256" :precision="0" aria-label="人数上限"/></a-form-item>
          <a-form-item label="说明"><a-textarea v-model="plan.description" :max-length="200" show-word-limit/></a-form-item>
        </template>
        <template v-else>
          <a-form-item label="租户管理员标识" required extra="填写私有登记 systemUsers 中未绑定的 subject。管理员首次用自己的登记凭据登录并设置账号密码。">
            <a-input v-model.trim="tenant.adminId" :disabled="editing" aria-label="租户管理员标识" placeholder="规范小写 UUID"/>
          </a-form-item>
          <a-form-item label="租户套餐" required>
            <a-select v-model="tenant.planId" aria-label="租户套餐">
              <a-option v-for="item in options" :key="item.id" :value="item.id" :disabled="!item.enabled || item.maxUsers<tenant.members">{{ item.name }} · {{ item.maxUsers }} 人</a-option>
            </a-select>
          </a-form-item>
          <a-form-item label="有效期至" required>
            <a-date-picker :model-value="new Date(tenant.expiresAt)" show-time :allow-clear="false" :style="{width:'100%'}"
              @change="changeExpiry"/>
            <a-button @click="tenant.expiresAt=new Date(Math.max(Date.now(),Date.parse(tenant.expiresAt))+365*86400000).toISOString()">续期一年</a-button>
          </a-form-item>
          <a-form-item label="联系人"><a-input v-model.trim="tenant.contact" :max-length="48"/></a-form-item>
          <a-form-item label="联系电话"><a-input v-model.trim="tenant.phone" placeholder="6 到 20 位数字，可使用国际区号"/></a-form-item>
        </template>
        <a-form-item :label="'启用'+noun"><a-switch v-model="current.enabled" :aria-label="'启用'+noun"/></a-form-item>
      </a-form>
    </a-modal>
  </section>
</template>

<style scoped>
.tenant-query{display:flex;gap:12px;flex-wrap:wrap}
.tenant-query>*:first-child{width:min(100%,320px)}
.tenant-query :deep(.arco-select-view){width:150px}
.tenant-form{max-height:65dvh;overflow-y:auto;padding:0 6px 0 1px}
.tenant-form :deep(.arco-form-item){margin-bottom:14px}
.tenant-features{display:flex;flex-wrap:wrap;gap:5px}
</style>
