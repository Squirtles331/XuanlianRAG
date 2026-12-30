<script setup lang="ts">
import { computed, ref } from 'vue'
import { day, eligiblePlans, featureChanges, featureNames, tenantPayload, type Tenant, type TenancyView, type TenantAction } from './model'
import { formatTime } from '../content/model'

const props = defineProps<{ view: TenancyView; original?: Tenant; action: TenantAction }>()
const emit = defineEmits<{ save: [payload: Omit<Tenant, 'members'>] }>()
const original = props.original
const edit = props.action === 'edit'
const renew = props.action === 'renew'
const alternatives = eligiblePlans(props.view.plans, original)
const draft = ref<Tenant>(original ? { ...original } : {
  name: '', id: '', enabled: true, planId: '', members: 1, expiresAt: '', adminId: '', contact: '', phone: '',
})
if (!original || props.action === 'switch') draft.value.planId = alternatives[0]?.id ?? ''
const base = Math.max(Date.now(), original ? Date.parse(original.expiresAt) : 0)
const expiry = ref(original && !renew ? Date.parse(original.expiresAt) : base + 30 * day)
const error = ref('')
const oldPlan = props.view.plans.find(plan => plan.id === original?.planId)
const selected = computed(() => props.view.plans.find(plan => plan.id === draft.value.planId))
const changes = computed(() => featureChanges(oldPlan?.features ?? [], selected.value?.features ?? []))
const options = props.view.plans.filter(plan => plan.enabled || plan === oldPlan).map(plan => {
  const short = plan.maxUsers < draft.value.members
  return {
    label: plan.name + ' · ' + plan.maxUsers + ' 人' + (short ? '（名额不足）' : !plan.enabled ? '（已停用）' : ''),
    value: plan.id, disabled: short || (!edit && plan === oldPlan),
  }
})

function submit() {
  try {
    emit('save', tenantPayload(draft.value, props.view, expiry.value, props.action, original))
    error.value = ''
  } catch (cause) {
    error.value = (cause as Error).message
  }
}
defineExpose({ submit })
</script>

<template>
  <a-form :model="draft" layout="vertical" @submit-success="submit">
    <template v-if="edit">
      <a-form-item label="租户名称" required>
        <a-input v-model="draft.name" placeholder="请输入租户名称" :max-length="48" show-word-limit />
      </a-form-item>
      <a-form-item label="租户标识" required extra="以小写字母开头，可包含数字、短横线和下划线。创建后不可修改。">
        <a-input v-model="draft.id" placeholder="请输入租户标识" :disabled="!!original" :max-length="32" />
      </a-form-item>
      <a-form-item label="管理员标识" required :extra="original ? '创建后不能更换管理员。' : '使用本机登记中未分配的主体 UUID，请勿填写登录凭据。'">
        <a-input v-model="draft.adminId" placeholder="请输入管理员标识" autocomplete="off" :disabled="!!original" :max-length="36" />
      </a-form-item>
    </template>
    <div v-else class="subject">
      <strong>{{ draft.name }}</strong>
      <div class="muted">{{ renew ? '原有效期至 ' + formatTime(draft.expiresAt) : '当前套餐 · ' + oldPlan?.name }}</div>
    </div>
    <a-form-item v-if="!renew" label="租户套餐" required>
      <a-select v-model="draft.planId" aria-label="租户套餐" placeholder="请选择租户套餐" :options="options" />
      <template #extra>
        <div v-if="selected" class="plan-summary" role="status">
          <b>已用 {{ draft.members }} / {{ selected.maxUsers }} 人</b>
          <div>可用功能 · {{ featureNames(selected).join('、') }}</div>
          <div v-if="!selected.enabled" class="warning">当前套餐已停用，租户暂时无法访问。</div>
          <div v-if="original && changes.removed.length" class="warning">收回 · {{ changes.removed.join('、') }}</div>
          <div v-if="original && changes.added.length">新增 · {{ changes.added.join('、') }}</div>
        </div>
      </template>
    </a-form-item>
    <a-form-item v-if="edit || renew" label="有效期至" required extra="按本机时区填写，到期后租户无法访问。">
      <div class="expiry">
        <a-date-picker v-model="expiry" value-format="timestamp" show-time :allow-clear="false" />
        <div v-if="renew" class="toolbar">
          <span class="muted">{{ Date.parse(draft.expiresAt) < base ? '从现在起延长' : '从原到期时间延长' }}</span>
          <a-link v-for="days in [30,90,365]" :key="days" @click="expiry = base + days * day">{{ days }} 天</a-link>
        </div>
      </div>
    </a-form-item>
    <a-alert v-if="renew">续期只更新有效期，保留租户和套餐的启停状态。</a-alert>
    <template v-if="edit">
      <a-form-item label="联系人"><a-input v-model="draft.contact" placeholder="选填联系人" :max-length="48" /></a-form-item>
      <a-form-item label="联系电话"><a-input v-model="draft.phone" placeholder="选填联系电话" :max-length="21" /></a-form-item>
      <a-form-item label="启用租户"><a-switch v-model="draft.enabled" /></a-form-item>
    </template>
    <a-alert v-if="error" type="error">{{ error }}</a-alert>
  </a-form>
</template>

<style scoped>
.subject { margin-bottom: 20px; }
.subject strong { font-size: 16px; line-height: 2; }
.plan-summary { width: 100%; padding: 10px 12px; background: var(--color-fill-1); border-radius: 6px; line-height: 1.8; }
.plan-summary b { color: var(--color-text-2); }
.warning { color: rgb(var(--orange-6)); }
.expiry, .expiry :deep(.arco-picker) { width: 100%; }
.toolbar { margin-top: 8px; }
</style>
