<script setup lang="ts">
import { computed, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type Values } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import DraftFields from './DraftFields.vue'

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const workspace = useWorkspace()
const profile = props.page.slug === 'edit'
const saved = computed(() => drafts.entries[props.page.path]?.values)
const values = ref<Values>({ ...saved.value })
const dirty = computed(() => props.page.fields.some(field => (values.value[field] ?? '') !== (saved.value?.[field] ?? '')))
const error = ref(false)
const fields = profile ? [...props.page.fields, '企业信息'] : ['项目','当前权限','申请权限','使用期限','申请原因']
function save() {
  if (workspace.accessBlocked || !workspace.authenticated) return
  error.value = !Object.values(values.value).some(value => value.trim())
  if (!error.value) drafts.save(props.page.path, values.value)
}
function clear() {
  if (!window.confirm('清空本页草稿和未保存内容？')) return
  drafts.discard(props.page.path)
  values.value = {}
  error.value = false
}
onBeforeRouteLeave(() => !workspace.authenticated || workspace.accessBlocked || !dirty.value ||
  window.confirm('有尚未保存的更改，离开后将丢失。继续离开？'))
</script>
<template>
  <form @submit.prevent="save" @input="error = false">
    <template v-for="item in fields" :key="item">
      <DraftFields v-if="page.fields.includes(item)" class="account-field" :fields="[item]" :values="values"
        @update="Object.assign(values, $event)" />
      <div v-else class="account-row"><span>{{ item }}</span><span>由企业管理员维护</span></div>
    </template>
    <footer class="account-actions">
      <div>
        <span v-if="error" role="alert">请先填写草稿内容。</span>
        <span v-else-if="saved && !dirty" role="status">已保留本次草稿，未提交。<RouterLink v-if="profile" to="/workspace/account/profile-result">查看记录</RouterLink></span>
        <span v-else>草稿仅保留到刷新或退出，未提交至企业服务。</span>
        <button type="button" class="text-button" :disabled="!dirty && !saved" @click="clear">清空</button>
      </div>
      <RouterLink class="button" :to="profile ? '/workspace/account/profile' : '/workspace/account/organizations'">取消</RouterLink>
      <button class="primary" type="submit">保存草稿</button>
    </footer>
  </form>
</template>
