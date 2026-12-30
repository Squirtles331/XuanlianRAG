<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { IconEmail, IconPhone } from '@arco-design/web-vue/es/icon'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { useAdmin } from '@/stores/admin'
import { profileError, type Profile } from './model'

defineOptions({ name: 'ContentProfile' })
const admin = useAdmin()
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
watch(() => admin.view.profile, reset)
function save() {
  if (!error.value) void admin.write('/profile', 'PUT', changes.value, '个人资料已保存')
}
</script>

<template>
  <div class="profile">
    <section class="panel identity">
      <a-avatar :size="78" :style="{ backgroundColor: avatarColor }">{{ Array.from(name)[0] }}</a-avatar>
      <h2>{{ name }}</h2>
      <div class="muted">{{ admin.view.displayName }}</div>
      <a-divider />
      <div class="muted"><icon-branch /> 所属部门</div>
      <p>{{ admin.view.department || '未分配部门' }}</p>
      <div class="muted"><icon-user-group /> 生效角色</div>
      <div v-if="admin.view.grantedRoles.length" class="roles">
        <a-tag v-for="(role, i) in admin.view.grantedRoles" :key="i" color="arcoblue"><span>{{ role }}</span></a-tag>
      </div>
      <p v-else>暂无角色</p>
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
</template>

<style scoped>
.profile { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: 14px; }
.identity { display: flex; align-items: center; flex-direction: column; padding: 38px 22px; text-align: center; overflow-wrap: anywhere; }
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
