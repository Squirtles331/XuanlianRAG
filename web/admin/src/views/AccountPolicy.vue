<script setup lang="ts">
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import { policyFields, validPolicy } from './access'

defineOptions({ name: 'AccountPolicy' })
const admin = useAdmin()
const policy = ref({ ...admin.view.account.policy! })
const valid = computed(() => validPolicy(policy.value))
const disabled = computed(() => admin.busy || admin.stale)
const platform = !admin.view.tenant
async function restore() {
  if (await admin.write('/accountPolicy', 'DELETE', undefined, '已恢复默认登录配置')) {
    policy.value = { ...admin.view.account.policy! }
  }
}
async function save() {
  if (disabled.value || !valid.value) return
  await admin.write('/accountPolicy', 'PUT', { ...policy.value, captcha: platform && policy.value.captcha }, '已保存登录配置')
}
</script>

<template>
  <section v-if="admin.view.account.policy" class="panel">
    <h2 class="panel-title">密码与登录配置</h2>
    <p class="muted">密码策略仅在{{ platform ? '平台' : '当前租户' }}内生效。缩短有效期后，已过期的账号需要重新登录并修改密码。</p>
    <a-form :model="policy" layout="vertical" class="policy" :disabled="disabled" @submit-success="save">
      <template v-for="(field, index) in policyFields" :key="field.key">
        <h3 v-if="index === 0 || index === 3">{{ index ? '密码错误锁定' : '密码要求' }}</h3>
        <a-form-item :label="field.label" :extra="field.min + ' 至 ' + field.max + ' ' + field.unit + '，' + field.help + '。'">
          <a-input-number v-model="policy[field.key]" :min="field.min" :max="field.max" :precision="0" mode="button"
            :input-attrs="{ 'aria-label': field.label }" />
        </a-form-item>
      </template>
      <template v-if="platform">
        <h3>图形验证码</h3>
        <div class="captcha">
          <a-switch v-model="policy.captcha" aria-label="登录时启用图形验证码" />
          <span>登录时启用图形验证码</span>
        </div>
        <p class="muted">对平台和所有租户的新登录生效。每张验证码有效期两分钟，核验一次后失效。</p>
      </template>
      <a-alert v-if="!valid" type="warning">请按提示范围填写各项整数。</a-alert>
      <div class="toolbar">
        <a-button html-type="submit" type="primary" :disabled="disabled || !valid">保存登录配置</a-button>
        <a-popconfirm :content="platform ? '恢复默认密码策略并关闭验证码？已设置的密码将保留。' : '恢复默认密码策略？已设置的密码将保留。'" @ok="restore">
          <a-button :disabled="disabled">恢复默认配置</a-button>
        </a-popconfirm>
      </div>
    </a-form>
  </section>
  <a-result v-else status="403" title="无权访问该页面" />
</template>

<style scoped>
.policy { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); max-width: 910px; gap: 0 22px; }
.policy :is(h3, .captcha, p, .toolbar, .arco-alert) { grid-column: 1 / -1; }
.policy h3 { margin: 12px 0 15px; padding-top: 16px; border-top: 1px solid var(--color-border-2); font-size: 15px; }
.captcha { display: flex; gap: 10px; align-items: center; }
.policy .toolbar { margin: 18px 0 6px; }
@media (max-width: 840px) { .policy { grid-template-columns: minmax(0,1fr); } }
</style>
