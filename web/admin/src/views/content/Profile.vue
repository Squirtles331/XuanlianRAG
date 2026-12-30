<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Message } from '@arco-design/web-vue'
import PasswordDialog from '@/components/PasswordDialog.vue'
import ImageControls from '@/components/ImageControls.vue'
import { IconEmail, IconPhone } from '@arco-design/web-vue/es/icon'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { useAdmin } from '@/stores/admin'
import { profileError, type Profile } from './model'

defineOptions({ name: 'ContentProfile' })
const admin = useAdmin()
const changingPassword = ref(false)
const account = computed(() => admin.view.account)
const disabled = computed(() => admin.stale || admin.busy)
async function rotateSession() {
  if (await admin.rotateSession()) Message.success('会话凭据已轮换')
}
const colors = [
  ['blue', '蓝色', '#165DFF'], ['green', '绿色', '#00897b'], ['purple', '紫色', '#722ed1'],
  ['orange', '橙色', '#d96014'], ['red', '红色', '#d13442'], ['gray', '灰色', '#687588'],
]
const draft = ref<Profile>({ ...admin.view.profile })
const columns = computed<ColumnItem<Profile>[]>(() => [
  { field: 'nickname', label: '昵称', type: 'input', props: { maxLength: 32, placeholder: admin.view.displayName } },
  { field: 'avatar', label: '头像颜色' },
  {
    field: 'email', label: '联系邮箱', type: 'input', slots: { prefix: IconEmail },
    props: { maxLength: 100, showWordLimit: false, placeholder: '填写常用邮箱' },
  },
  {
    field: 'phone', label: '联系电话', type: 'input', slots: { prefix: IconPhone },
    props: { maxLength: 21, showWordLimit: false, placeholder: '6 至 20 位数字，可带国际区号' },
    formItemProps: { extra: '联系方式仅保存在本机，保存时不会发送验证消息。' },
  },
])
const name = computed(() => draft.value.nickname.trim() || admin.view.displayName)
const avatarColor = computed(() => colors.find(c => c[0] === draft.value.avatar)?.[2])
const changes = computed(() => ({
  nickname: draft.value.nickname.trim(), avatar: draft.value.avatar,
  email: draft.value.email.trim(), phone: draft.value.phone.trim(),
}))
const error = computed(() => profileError(changes.value))
function reset() {
  draft.value = { ...admin.view.profile }
}
// 上传头像和轮换会话也会返回快照。只有资料本身发生变化才重置输入。
watch(() => admin.view.profile, (next, previous) => {
  if ((Object.keys(next) as (keyof Profile)[]).some(key => next[key] !== previous[key])) reset()
})
function save() {
  if (!error.value) void admin.write('/profile', 'PUT', changes.value, '个人资料已保存')
}
</script>

<template>
  <div class="profile">
    <section class="panel identity">
      <a-avatar :key="admin.view.images.avatar ? 'image' : 'text'" :size="78" :style="{ backgroundColor: avatarColor }">
        <img v-if="admin.view.images.avatar" :src="'data:image/png;base64,' + admin.view.images.avatar" alt="我的头像" />
        <span v-else>{{ Array.from(name)[0] }}</span>
      </a-avatar>
      <h2>{{ name }}</h2>
      <div class="muted">{{ admin.view.displayName }}</div>
      <div class="portrait"><ImageControls kind="avatar" /></div>
      <a-divider />
      <div class="muted"><icon-branch /> 所属部门</div>
      <p>{{ admin.view.department || '未分配部门' }}</p>
      <div class="muted"><icon-user-group /> 生效角色</div>
      <div v-if="admin.view.grantedRoles.length" class="roles">
        <a-tag v-for="(role, i) in admin.view.grantedRoles" :key="i" color="arcoblue"><span>{{ role }}</span></a-tag>
      </div>
      <p v-else>暂无角色</p>
    </section>
    <div class="stack">
      <section class="panel">
        <h2 class="panel-title">账号安全</h2>
        <div class="account">
          <div class="account-data">
            <strong>登录账号</strong>
            <span>{{ account.username || '尚未设置' }}</span>
            <a-tag v-if="admin.view.tenant">租户编码 · {{ admin.view.tenant.id }}</a-tag>
          </div>
          <a-button type="primary" size="small" :disabled="disabled" @click="changingPassword = true">
            {{ account.configured ? '修改账号密码' : '设置账号密码' }}
          </a-button>
          <span v-if="account.configured && account.expiresAt" class="muted">密码有效期至 {{ new Date(account.expiresAt).toLocaleString('zh-CN') }}</span>
          <span v-else class="muted">设置账号密码后，可以直接用{{ admin.view.tenant ? '租户编码、' : '' }}账号和密码登录。</span>
        </div>
        <div class="account">
          <strong>当前会话</strong>
          <a-button size="small" :disabled="disabled" @click="rotateSession">
            <template #icon><icon-refresh /></template>刷新会话
          </a-button>
          <span class="muted">轮换当前会话的访问令牌和刷新令牌，首次登录的总时限保持不变。</span>
        </div>
      </section>
      <section class="panel">
        <h2 class="panel-title">个人资料</h2>
        <GiForm v-model="draft" :columns="columns" layout="vertical" class="editor" @submit-success="save">
          <template #avatar>
            <a-radio-group v-model="draft.avatar">
              <a-space wrap>
                <a-radio v-for="color in colors" :key="color[0]" :value="color[0]">
                  <span class="swatch" :style="{ backgroundColor: color[2] }" />{{ color[1] }}
                </a-radio>
              </a-space>
            </a-radio-group>
          </template>
          <a-alert v-if="error" type="error">{{ error }}</a-alert>
          <a-space class="footer">
            <a-button type="primary" html-type="submit" :disabled="admin.busy || admin.stale || !!error">保存资料</a-button>
            <a-button @click="reset">重置</a-button>
          </a-space>
        </GiForm>
      </section>
    </div>
    <PasswordDialog v-if="changingPassword" @close="changingPassword = false" />
  </div>
</template>

<style scoped>
.profile { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: 14px; }
.identity { display: flex; align-items: center; flex-direction: column; padding: 38px 22px; text-align: center; overflow-wrap: anywhere; }
.portrait { margin-top: 14px; }
.account { display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 6px 12px; align-items: center; margin-top: 14px; }
.account + .account { border-top: 1px solid var(--color-border-2); padding-top: 14px; }
.account .muted { grid-column: 1 / -1; }
.account-data { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; overflow-wrap: anywhere; }
@media (max-width: 490px) { .account { grid-template-columns: minmax(0,1fr); justify-items: start; } }
.identity h2 { margin: 14px 0 6px; font-size: 20px; }
.identity p { margin: 8px 0 20px; }
.roles { display: flex; flex-wrap: wrap; max-width: 100%; margin-top: 10px; gap: 6px; justify-content: center; }
.roles .arco-tag { height: auto; max-width: 100%; white-space: normal; line-height: 1.6; padding: 3px 8px; }
.roles span { min-width: 0; overflow-wrap: anywhere; }
.editor { max-width: 600px; margin: 22px 0 0; }
.footer { margin-top: 12px; }
.swatch { display: inline-block; height: 12px; width: 12px; border-radius: 50%; margin-right: 5px; }
@media (max-width: 820px) { .profile { grid-template-columns: minmax(0,1fr); } .identity { padding: 20px; } }
</style>
