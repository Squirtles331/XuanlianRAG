<script setup lang="ts">
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import { validPassword } from './model'
defineOptions({ name: 'PasswordDialog' })
const props = defineProps<{ user?: { id: string; name: string } }>()
const emit = defineEmits<{ close: [] }>()
const admin = useAdmin()
const account = admin.view.account
const revision = admin.view.revision
const current = ref('')
const password = ref('')
const repeated = ref('')
const needsCurrent = !props.user && account.configured
const disabled = computed(() => admin.busy || admin.stale || revision !== admin.view.revision
  || (needsCurrent && !current.value) || !validPassword(password.value, account.minLength)
  || password.value !== repeated.value)
async function save() {
  if (disabled.value) return false
  const replacement = password.value
  const request = props.user
    ? admin.write('/resets/' + props.user.id, 'PUT', { replacement }, '密码已重置')
    : admin.write('/password', 'PUT', { current: current.value, replacement })
  current.value = password.value = repeated.value = ''
  return request
}
</script>

<template>
  <a-modal visible :title="user ? '重置密码' : (needsCurrent ? '修改管理密码' : '设置管理密码')"
    width="min(450px, 94vw)" :mask-closable="false" :ok-text="user ? '确认重置' : '保存密码'"
    :ok-button-props="{ disabled: !!disabled }" :on-before-ok="save" @ok="emit('close')" @cancel="emit('close')">
    <a-alert v-if="user" type="warning">将结束「{{ user.name }}」的全部会话。下次登录需输入临时密码，并设置新密码。</a-alert>
    <a-alert v-else>保存后会退出当前账号的全部会话。再次登录需同时使用管理凭据和管理密码。</a-alert>
    <a-form :model="{}" layout="vertical" style="margin-top:18px" @submit.prevent>
      <a-form-item v-if="needsCurrent" label="当前管理密码">
        <a-input-password v-model="current" autocomplete="off" :max-length="128" />
      </a-form-item>
      <a-form-item :label="user ? '临时密码' : '新管理密码'"
        :extra="'至少 ' + account.minLength + ' 位，包含字母和数字，不含空白。不能复用最近 ' + account.history + ' 次密码。'">
        <a-input-password v-model="password" autocomplete="new-password" :max-length="128" />
      </a-form-item>
      <a-form-item label="再次输入密码" :help="repeated && repeated !== password ? '两次输入不一致' : undefined"
        :validate-status="repeated && repeated !== password ? 'error' : undefined">
        <a-input-password v-model="repeated" autocomplete="new-password" :max-length="128" />
      </a-form-item>
    </a-form>
  </a-modal>
</template>
