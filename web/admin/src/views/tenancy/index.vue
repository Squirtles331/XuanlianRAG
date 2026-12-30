<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import type { TableColumnData } from '@arco-design/web-vue'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import { useAdmin } from '@/stores/admin'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import GiCellTag from '@/components/GiCell/GiCellTag.vue'
import GiCellTags from '@/components/GiCell/GiCellTags.vue'
import { formatTime } from '../content/model'
import PlanForm from './PlanForm.vue'
import TenantForm from './TenantForm.vue'
import {
  day, eligiblePlans, featureNames, matches, statuses, tenancyStatus, togglePayload,
  type Plan, type Query, type Tenant, type TenantAction,
} from './model'

defineOptions({ name: 'TenancyCenter' })
const { page } = defineProps<{ page: 'tenants' | 'plans' }>()
const admin = useAdmin()
const router = useRouter()
const tenants = page === 'tenants'
const kind = tenants ? '租户' : '套餐'
const view = computed(() => admin.view.tenancy)
const plans = computed(() => view.value?.plans ?? [])
const bindings = computed(() => view.value?.tenants ?? [])
const locked = computed(() => admin.busy || admin.stale || !admin.view.admin || !view.value)
const now = ref(Date.now())
// 仅在某个租户剩余天数发生变化时重算列表，避免定时刷新反复重置当前页。
let timer: number
function scheduleExpiry() {
  window.clearTimeout(timer)
  now.value = Date.now()
  const remainingDays = bindings.value.map(item => Date.parse(item.expiresAt) - now.value).filter(ms => ms > 0)
  if (remainingDays.length) timer = window.setTimeout(scheduleExpiry, Math.min(...remainingDays.map(ms => ms % day || day)))
}
onMounted(() => { if (tenants) watch(bindings, scheduleExpiry, { immediate: true }) })
onBeforeUnmount(() => window.clearTimeout(timer))

const related = router.options.history.state?.tenancyPlan
const filters = ref<Query>({ query: '', plan: tenants ? plans.value.find(plan => plan.id === related)?.id : undefined })
const placeholder = tenants ? '搜索租户名称、标识或联系人' : '搜索套餐名称、标识或功能'
const searchFields = computed<ColumnItem<Query>[]>(() => [
  {
    field: 'query', type: 'input', label: placeholder, span: { xs: 24, sm: 12, xl: 7 },
    props: { placeholder }, slots: { prefix: IconSearch },
  },
  {
    field: 'status', type: 'select', label: '筛选' + kind + '状态', span: { xs: 12, sm: 6, xl: 4 },
    props: { placeholder: '全部状态', options: tenants ? [...statuses, { label: '7 天内到期', value: 'soon' }] : statuses.slice(0, 2) },
  },
  {
    field: 'plan', type: 'select', label: '筛选租户套餐', show: tenants, span: { xs: 12, sm: 12, xl: 5 },
    props: { placeholder: '全部套餐', allowSearch: true, options: plans.value.map(plan => ({ value: plan.id, label: plan.name })) },
  },
])
function reset() { filters.value = { query: '' } }

const columns: TableColumnData[] = [
  { title: kind + '名称', dataIndex: 'name', slotName: 'identity', width: 195 },
  ...(tenants ? [
    { title: '租户套餐', dataIndex: 'planName', width: 150 },
    { title: '名额使用', dataIndex: 'members', slotName: 'quota', width: 130 },
    { title: '有效期至', dataIndex: 'expiresAt', slotName: 'expiry', width: 175 },
  ] : [
    { title: '人数上限', dataIndex: 'maxUsers', width: 100 },
    { title: '套餐功能', dataIndex: 'features', slotName: 'features', width: 285 },
    { title: '关联租户', dataIndex: 'assigned', slotName: 'assigned', width: 115 },
  ]),
  { title: '状态', dataIndex: 'status', slotName: 'status', width: 106 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', fixed: 'right', width: tenants ? 298 : 198 },
]

function describe(plan: Plan, tenant?: Tenant) {
  const item = tenant ?? plan
  const assigned = bindings.value.filter(row => row.planId === plan.id)
  const remaining = tenant ? Math.ceil((Date.parse(tenant.expiresAt) - now.value) / day) : 0
  const canSwitch = tenant && eligiblePlans(plans.value, tenant).length > 0
  return {
    id: item.id, name: item.name, enabled: item.enabled, plan, tenant, assigned, remaining,
    planName: plan.name, maxUsers: plan.maxUsers, status: tenancyStatus(item, plan, now.value),
    switchReason: remaining <= 0 ? '请先续期' : canSwitch ? '' : '暂无其他已启用且名额充足的套餐',
    toggleReason: tenant && !item.enabled && (remaining <= 0 || !plan.enabled) ? '请先续期并确认套餐已启用' : '',
    deleteReason: item.enabled ? '请先停用' + kind : !tenant && assigned.length ? '请先变更所有关联租户的套餐'
      : tenant && tenant.members > 1 ? '请先移除租户成员' : '',
  }
}
type Row = ReturnType<typeof describe>
const all = computed(() => tenants
  ? bindings.value.map(row => describe(plans.value.find(plan => plan.id === row.planId)!, row))
  : plans.value.map(plan => describe(plan)))
const rows = computed(() => all.value.filter(row => matches(row.tenant ?? row.plan, row.plan, filters.value, now.value)))
const unavailable = computed(() => tenants && !plans.value.some(plan => plan.enabled))
const limit = computed(() => all.value.length >= 32)
const createHint = computed(() => limit.value ? kind + '数量已达 32 个上限' : unavailable.value ? '请先创建并启用一个套餐' : '')

const details = shallowRef<Row>()
const editor = shallowRef<{ action: TenantAction; row?: Row; revision: number }>()
const form = ref<{ submit(): void }>()
const confirm = shallowRef<{ row: Row; remove: boolean; action: string; impact: string; revision: number }>()
function edit(row?: Row, action: TenantAction = 'edit') {
  if (locked.value || (!row && createHint.value)) return
  editor.value = { action, row, revision: admin.view.revision }
}
const title = computed(() => {
  if (editor.value?.action === 'renew') return '租户续期'
  if (editor.value?.action === 'switch') return '变更套餐'
  return (editor.value?.row ? '编辑' : '新增') + kind
})
const outdated = computed(() => admin.stale || (editor.value && editor.value.revision !== admin.view.revision))
async function save(payload: Plan | Omit<Tenant, 'members'>) {
  if (locked.value || !editor.value || outdated.value) return
  const { row, action } = editor.value
  const message = action === 'renew' ? '租户已续期' : action === 'switch' ? '已变更租户套餐' : kind + '已保存'
  if (await admin.write('/' + page + (row ? '/' + row.id : ''), row ? 'PUT' : 'POST', payload, message)) {
    editor.value = undefined
    if (!row) reset()
  }
}

function ask(row: Row, remove = false) {
  if (locked.value || (remove ? row.deleteReason : row.toggleReason)) return
  const action = remove ? '删除' : row.enabled ? '停用' : '启用'
  const impact = remove
    ? (tenants ? '仅能删除已恢复初始配置、没有业务数据的租户。已有任务批次的租户只能停用。' : '') + '删除后无法恢复。'
    : (tenants ? '该租户下的账号' : '此套餐关联的 ' + row.assigned.length + ' 个租户')
      + (row.enabled ? '将失去访问权限。' : '在套餐启用且未过期时可重新访问。')
  confirm.value = { row, remove, action, impact, revision: admin.view.revision }
}
async function apply() {
  if (!confirm.value || locked.value || confirm.value.revision !== admin.view.revision) return false
  const { row, remove, action } = confirm.value
  return admin.write('/' + page + '/' + row.id, remove ? 'DELETE' : 'PUT',
    remove ? undefined : togglePayload(row.tenant ?? row.plan), kind + '已' + action)
}
</script>

<template>
  <section v-if="view && admin.view.admin" class="panel stack">
    <GiForm v-model="filters" search :columns="searchFields" :grid-item-props="{ span: { xs: 12, sm: 6, xl: 3 } }" @reset="reset" />
    <PanelTable :rows="rows" :columns="columns">
      <template #toolbar>
        <a-button type="primary" :disabled="locked || !!createHint" :title="createHint" @click="edit()">
          <template #icon><icon-plus /></template>新增{{ kind }}
        </a-button>
        <a-button v-if="tenants" @click="router.push('/plans')"><template #icon><icon-apps /></template>管理套餐</a-button>
        <span class="muted" role="status">{{ createHint || (tenants ? '到期时间按本机时区显示' : '人数上限包含管理员和已停用账号') }}</span>
      </template>
      <template #empty>
        <a-empty :description="all.length ? '没有匹配的' + kind : unavailable ? '暂无可用套餐' : '暂无' + kind">
          <template #extra>
            <a-link v-if="all.length" @click="reset">清空筛选</a-link>
            <span v-else class="muted">{{ unavailable ? '先在租户套餐中配置可用功能与人数上限' : tenants ? '新增租户并绑定独立管理员账号' : '新增套餐，选择可用功能和每个租户的人数上限' }}</span>
          </template>
        </a-empty>
      </template>
      <template #identity="{ record }">
        <a-link @click="details = record">{{ record.name }}</a-link>
        <small class="muted">{{ record.id }}</small>
      </template>
      <template #status="{ record }"><GiCellTag :dict="statuses" :value="record.status" /></template>
      <template #quota="{ record }">
        {{ record.tenant.members }} / {{ record.maxUsers }} 人
        <a-progress :percent="record.tenant.members / record.maxUsers" :show-text="false" :stroke-width="5" />
      </template>
      <template #expiry="{ record }">
        {{ formatTime(record.tenant.expiresAt) }}
        <small v-if="record.remaining <= 7" class="warning">{{ record.remaining <= 0 ? '已到期' : record.remaining + ' 天内到期' }}</small>
      </template>
      <template #features="{ record }"><GiCellTags :data="featureNames(record.plan)" color="arcoblue" /></template>
      <template #assigned="{ record }">
        <a-link v-if="record.assigned.length" title="查看租户"
          @click="router.push({name:'tenants', state:{tenancyPlan:record.id}})">{{ record.assigned.length }} 个 <icon-right /></a-link>
        <span v-else>0 个</span>
      </template>
      <template #actions="{ record }">
        <a-space :size="4" wrap>
          <a-link @click="details = record">详情</a-link>
          <a-link :disabled="locked" @click="edit(record)">编辑</a-link>
          <template v-if="tenants">
            <a-link :disabled="locked || !!record.switchReason" :title="record.switchReason" @click="edit(record, 'switch')">变更套餐</a-link>
            <a-link :disabled="locked" @click="edit(record, 'renew')">续期</a-link>
          </template>
          <a-link :disabled="locked || !!record.toggleReason" :title="record.toggleReason" @click="ask(record)">{{ record.enabled ? '停用' : '启用' }}</a-link>
          <a-link :disabled="locked || !!record.deleteReason" :title="record.deleteReason" status="danger" @click="ask(record, true)">删除</a-link>
        </a-space>
      </template>
    </PanelTable>

    <a-drawer v-if="editor" visible :title="title" width="min(540px, 100vw)" :mask-closable="false"
      :ok-loading="admin.busy" :ok-button-props="{ disabled: outdated }"
      :ok-text="editor.action === 'renew' ? '确认续期' : editor.action === 'switch' ? '确认变更' : '保存'"
      @cancel="editor=undefined" @ok="form?.submit()">
      <a-alert v-if="outdated" type="warning">数据已变化，请关闭并刷新后重试。</a-alert>
      <TenantForm v-if="tenants" ref="form" :view="view" :action="editor.action" :original="editor.row?.tenant" @save="save" />
      <PlanForm v-else ref="form" :view="view" :original="editor.row?.plan" @save="save" />
    </a-drawer>

    <a-drawer v-if="details" visible :title="kind + '详情'" width="min(500px, 100vw)" :footer="false" @cancel="details=undefined">
      <a-descriptions :column="1" bordered>
        <a-descriptions-item label="名称">{{ details.name }}</a-descriptions-item>
        <a-descriptions-item label="标识">{{ details.id }}</a-descriptions-item>
        <a-descriptions-item label="状态"><GiCellTag :dict="statuses" :value="details.status" /></a-descriptions-item>
        <template v-if="details.tenant">
          <a-descriptions-item label="管理员标识">{{ details.tenant.adminId }}</a-descriptions-item>
          <a-descriptions-item label="联系人">{{ details.tenant.contact || '—' }}</a-descriptions-item>
          <a-descriptions-item label="联系电话">{{ details.tenant.phone || '—' }}</a-descriptions-item>
          <a-descriptions-item label="有效期至">{{ formatTime(details.tenant.expiresAt) }}</a-descriptions-item>
          <a-descriptions-item label="租户套餐">{{ details.planName }}{{ details.plan.enabled ? '' : '（已停用）' }}</a-descriptions-item>
          <a-descriptions-item label="名额使用">{{ details.tenant.members }} / {{ details.maxUsers }} 人</a-descriptions-item>
        </template>
        <template v-else>
          <a-descriptions-item label="人数上限">{{ details.maxUsers }} 人</a-descriptions-item>
          <a-descriptions-item label="关联租户">{{ details.assigned.map(row => row.name).join('、') || '暂无' }}</a-descriptions-item>
          <a-descriptions-item label="套餐说明">{{ details.plan.description || '—' }}</a-descriptions-item>
        </template>
        <a-descriptions-item label="套餐功能"><a-space wrap><a-tag v-for="label in featureNames(details.plan)" :key="label">{{ label }}</a-tag></a-space></a-descriptions-item>
      </a-descriptions>
    </a-drawer>

    <a-modal v-if="confirm" visible :title="confirm.action + kind" :ok-text="'确认' + confirm.action"
      :ok-button-props="{ status: confirm.remove || confirm.row.enabled ? 'danger' : 'normal', disabled: locked }"
      :on-before-ok="apply" @cancel="confirm=undefined" @ok="confirm=undefined">
      确定{{ confirm.action }}{{ kind }}「{{ confirm.row.name }}」吗？{{ confirm.impact }}
    </a-modal>
  </section>
  <a-result v-else status="403" title="无权访问该页面" />
</template>

<style scoped>
small { display: block; margin-top: 3px; }
.warning { color: rgb(var(--orange-6)); }
</style>
