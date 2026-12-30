<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import { passwordError, usernameHint } from '@/views/access'
import type { Entry } from '@/views/org/model'

const props = defineProps<{ member?: Entry }>()
const emit = defineEmits<{ close: [] }>()
const admin = useAdmin()
const { account, revision } = admin.view
const requireCurrent = !props.member && account.configured
const owner = !props.member && admin.view.admin
const title = props.member ? '重置密码' : requireCurrent ? '修改账号密码' : '设置账号密码'
const draft = reactive({
  username: props.member ? admin.view.usernames[props.member.id] || '' : account.username || (owner ? 'admin' : ''),
  current: '', replacement: '', confirm: '',
})
const error = ref('')
const stale = computed(() => admin.stale || revision !== admin.view.revision)
const disabled = computed(() => admin.busy || stale.value)
function clearPasswords() {
  draft.current = draft.replacement = draft.confirm = ''
}
onBeforeUnmount(clearPasswords)
async function save() {
  if (disabled.value) return
  const { username, current, replacement } = draft
  error.value = passwordError(draft, { requireCurrent, owner, minLength: account.minLength })
  if (error.value) return
  // 口令只在当前弹窗与本次请求中存在。管理员重置时不提交本人密码。
  clearPasswords()
  if (props.member) {
    const ok = await admin.write('/resets/' + props.member.id, 'PUT', { username, replacement }, '已重置密码')
    if (ok) emit('close')
  } else {
    // 保存后服务端撤销所有会话，登录页由会话状态统一切换。
    if (await admin.write('/password', 'PUT', { username, current, replacement }, '')) emit('close')
  }
}
</script>

<template>
  <a-modal visible :title="title" :mask-closable="false" :closable="!admin.busy" :esc-to-close="!admin.busy"
    @cancel="emit('close')">
    <a-alert v-if="member">将结束「{{ member.name }}」的全部会话。该成员使用临时密码登录时须先设置新密码。</a-alert>
    <a-alert v-else>保存后会退出所有会话。下次请用{{ admin.view.tenant ? '租户编码「' + admin.view.tenant.id + '」、' : '' }}账号和新密码登录。</a-alert>
    <a-form class="password-form" layout="vertical" :model="draft" :disabled="disabled" @submit-success="save">
      <a-form-item label="登录账号" required :extra="usernameHint">
        <a-input v-model="draft.username" :max-length="32"
          :input-attrs="{ id: 'account-username', autocomplete: 'username', 'aria-label': '登录账号', spellcheck: false }" />
      </a-form-item>
      <a-form-item v-if="requireCurrent" label="当前密码" required>
        <a-input-password v-model="draft.current" :max-length="128"
          :input-attrs="{ id: 'account-current', autocomplete: 'current-password', 'aria-label': '当前密码' }" />
      </a-form-item>
      <a-form-item :label="member ? '临时密码' : '新密码'" required
        :extra="'至少 ' + account.minLength + ' 位，包含字母和数字，不含空白。不能重复使用最近 ' + account.history + ' 次密码。'">
        <a-input-password v-model="draft.replacement" :max-length="128"
          :input-attrs="{ id: 'account-new', autocomplete: 'new-password', 'aria-label': member ? '临时密码' : '新密码' }" />
      </a-form-item>
      <a-form-item label="确认密码" required>
        <a-input-password v-model="draft.confirm" :max-length="128"
          :input-attrs="{ id: 'account-confirm', autocomplete: 'new-password', 'aria-label': '确认密码' }" @press-enter="save" />
      </a-form-item>
      <a-alert v-if="stale" type="warning">请关闭弹窗并刷新，核对账号后再设置。</a-alert>
      <a-alert v-else-if="error" type="error">{{ error }}</a-alert>
    </a-form>
    <template #footer>
      <a-space>
        <a-button :disabled="admin.busy" @click="emit('close')">取消</a-button>
        <a-button type="primary" :disabled="disabled" :loading="admin.busy" @click="save">{{ member ? '确认重置' : '保存密码' }}</a-button>
      </a-space>
    </template>
  </a-modal>
</template>

<style scoped>
.password-form { margin-top: 20px; }
</style>
