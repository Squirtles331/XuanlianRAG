<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { useAdmin } from '@/stores/admin'
import { limits, validPolicy, type Policy } from './model'

defineOptions({ name: 'AccountPolicy' })
const admin = useAdmin()
const tenant = !!admin.view.tenant
const draft = ref<Policy>({ ...admin.view.account.policy! })
watch(() => admin.view.account.policy, policy => { if (policy) draft.value = { ...policy } })
const disabled = computed(() => admin.busy || admin.stale)
const columns: ColumnItem<Policy>[] = limits.map(([field, label, min, max, unit, hint]) => ({
  field, label: label + '（' + unit + '）', type: 'input-number',
  props: { min, max, mode: 'button', precision: 0, allowClear: false },
  span: { xs: 24, sm: 12, lg: 8 },
  formItemProps: { extra: min + '–' + max + '，' + hint },
}))
function save() {
  if (disabled.value || !validPolicy(draft.value)) return
  return admin.write('/accountPolicy', 'PUT', { ...draft.value, captcha: !tenant && draft.value.captcha }, '登录配置已保存')
}
</script>

<template>
  <section class="panel">
    <div class="policy-header">
      <h2 class="panel-title">密码与登录配置</h2>
      <a-tag color="arcoblue">{{ tenant ? admin.view.tenant?.name : '平台管理' }}</a-tag>
    </div>
    <p class="muted">密码策略仅对当前空间中已设置管理密码的账号生效。所有账号登录时都需要管理凭据。</p>
    <a-divider />
    <h3><icon-safe /> 管理密码</h3>
    <GiForm v-model="draft" :disabled="disabled" :columns="columns.slice(0,3)" layout="vertical" @submit-success="save" />
    <h3><icon-lock /> 密码错误锁定</h3>
    <GiForm v-model="draft" :disabled="disabled" :columns="columns.slice(3)" layout="vertical" @submit-success="save" />
    <template v-if="!tenant">
      <h3><icon-check-circle /> 图形校验</h3>
      <a-space>
        <a-switch v-model="draft.captcha" aria-label="登录时启用图形验证码" :disabled="disabled" />
        登录时启用图形验证码
      </a-space>
      <p class="muted">适用于平台及所有租户。验证码在两分钟内有效，校验后立即失效。</p>
    </template>
    <a-divider />
    <a-space wrap>
      <a-button type="primary" :disabled="disabled || !validPolicy(draft)" @click="save">保存登录配置</a-button>
      <a-popconfirm :content="'恢复默认密码策略' + (tenant ? '' : '并关闭图形验证码') + '？已设置的密码会保留。'"
        ok-text="确认恢复" @ok="admin.write('/accountPolicy', 'DELETE', undefined, '已恢复默认登录配置')">
        <a-button :disabled="disabled">恢复默认配置</a-button>
      </a-popconfirm>
    </a-space>
  </section>
</template>

<style scoped>
.policy-header,h3 { display: flex; align-items: center; gap: 10px; }
h3 { margin: 10px 0 18px; font-size: 15px; }
h3 .arco-icon { color: rgb(var(--primary-6)); font-size: 18px; }
.gi-form { max-width: 920px; }
.gi-form :deep(.arco-input-number) { width: min(100%,245px); }
.muted { line-height: 1.7; }
</style>
